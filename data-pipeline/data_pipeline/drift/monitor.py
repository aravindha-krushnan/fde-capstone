"""Model drift monitoring for the fraud model (brief, Requirement 2).

Reference: the active model's precision and recall on the validation split, frozen once to
database/ml/drift_reference_v1.json with a SHA-256 file. The reference is read from validation rows
only. The split's test rows are never read here.

Monitoring: for each weekly window ending at the dataset's as_of, the same two numbers are computed
from the stored alert flags and the labels. A metric is degraded when the 95% Wilson upper bound of
the window's value is below the reference value. That means the drop is larger than sampling noise
allows, so an unlucky week alone does not trigger it. A window needs enough positives (recall) or
alerts (precision) before it is judged at all.

Each degraded metric in the latest window is written to drift_alerts once (idempotent). The
ground-truth labels (gt_fraud) are the evaluation labels of this prototype. In production, labels
come from analyst decisions and chargebacks, which arrive later.

The reference is one point estimate from 200 validation rows (60 frauds, 49 alerts), so it is itself
noisy. This is a prototype monitor, not a validated one. Its thresholds are configured.
"""

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..gateway import store
from ..timeutils import iso_utc, parse_utc

ML_DIR = Path(__file__).resolve().parents[3] / "database" / "ml"
REFERENCE_NAME = "drift_reference_v1"
MODEL_VERSION = "model_v2"
RULES_VERSION = "rules_v2"
SPLIT_VERSION = "split_v1"
REFERENCE_SET = "validation"

WINDOW_DAYS = 7
WINDOW_COUNT = 5
MIN_POSITIVES = 20   # Configured: labelled frauds in a window before recall is judged.
MIN_ALERTS = 20      # Configured: alerts in a window before precision is judged.
Z = 1.96             # 95% two-sided Wilson interval.

DRIFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS drift_alerts (
    model_version TEXT NOT NULL,
    window_end TEXT NOT NULL,
    metric TEXT NOT NULL CHECK (metric IN ('precision', 'recall')),
    value REAL NOT NULL,
    reference REAL NOT NULL,
    upper_bound REAL NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (model_version, window_end, metric)
);
"""


class DriftError(ValueError):
    """A reference was missing, altered, or inconsistent. The message is a fixed reason."""


def wilson_interval(successes: int, trials: int) -> tuple[float, float]:
    """95% Wilson score interval for a proportion. (0, 1) when there are no trials."""
    if trials == 0:
        return 0.0, 1.0
    p = successes / trials
    z2 = Z * Z
    denominator = 1 + z2 / trials
    centre = (p + z2 / (2 * trials)) / denominator
    half = Z * math.sqrt(p * (1 - p) / trials + z2 / (4 * trials * trials)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def _metrics(rows: list[tuple[int, int]]) -> dict[str, Any]:
    """rows: (alert, label). Returns counts and the two metrics (None where undefined)."""
    alerts = sum(a for a, _ in rows)
    positives = sum(y for _, y in rows)
    tp = sum(1 for a, y in rows if a and y)
    return {
        "rows": len(rows), "positives": positives, "alerts": alerts, "true_positives": tp,
        "precision": round(tp / alerts, 4) if alerts else None,
        "recall": round(tp / positives, 4) if positives else None,
    }


def _labelled(connection: sqlite3.Connection, start: str | None, end: str | None, txns: set[str] | None = None):
    """Scored, labelled rows for the monitored model, optionally within a time range or a set of IDs."""
    sql = """
        SELECT s.txn_id, s.alert, t.gt_fraud, t.timestamp FROM scores s
        JOIN transactions t ON t.txn_id = s.txn_id
        WHERE s.rules_version = ? AND s.model_version = ? AND t.gt_fraud IS NOT NULL
    """
    params: list[Any] = [RULES_VERSION, MODEL_VERSION]
    if start is not None:
        sql += " AND t.timestamp >= ? AND t.timestamp < ?"
        params += [start, end]
    rows = connection.execute(sql, params).fetchall()
    if txns is not None:
        rows = [r for r in rows if r["txn_id"] in txns]
    return rows


def compute_reference(database_path: Path, split_path: Path | None = None) -> dict[str, Any]:
    """Precision and recall of the monitored model on the validation split. Read-only."""
    split = json.loads((split_path or ML_DIR / f"{SPLIT_VERSION}.json").read_text(encoding="utf-8"))
    validation = {txn for txn, name in split["assignments"].items() if name == REFERENCE_SET}
    connection = store.connect(database_path)
    try:
        rows = _labelled(connection, None, None, validation)
    finally:
        connection.close()
    metrics = _metrics([(r["alert"], r["gt_fraud"]) for r in rows])
    if metrics["precision"] is None or metrics["recall"] is None:
        raise DriftError("reference set has no alerts or no frauds")
    return {
        "reference_version": REFERENCE_NAME, "model_version": MODEL_VERSION, "rules_version": RULES_VERSION,
        "split_version": SPLIT_VERSION, "reference_set": REFERENCE_SET, **metrics,
    }


def freeze_reference(database_path: Path, out_dir: Path = ML_DIR, split_path: Path | None = None) -> dict[str, Any]:
    """Write the reference once, with its SHA-256. Refuses to overwrite an existing reference."""
    target = out_dir / f"{REFERENCE_NAME}.json"
    if target.exists():
        raise DriftError("reference already frozen")
    document = compute_reference(database_path, split_path)
    body = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    target.write_bytes(body)  # Bytes, not text: no line-ending conversion, so the checksum stays exact.
    digest = hashlib.sha256(body).hexdigest()
    (out_dir / f"{REFERENCE_NAME}.sha256").write_bytes(f"{digest}  {target.name}\n".encode("utf-8"))
    return document


def load_reference(out_dir: Path = ML_DIR) -> dict[str, Any]:
    """Read the reference and verify its SHA-256. A changed or missing file is refused."""
    target = out_dir / f"{REFERENCE_NAME}.json"
    hash_file = out_dir / f"{REFERENCE_NAME}.sha256"
    if not target.is_file() or not hash_file.is_file():
        raise DriftError("reference missing")
    raw = target.read_bytes()
    expected = hash_file.read_bytes().decode("utf-8").split()[0]
    if hashlib.sha256(raw).hexdigest() != expected:
        raise DriftError("reference does not match its checksum")
    return json.loads(raw.decode("utf-8"))


def _default_as_of(connection: sqlite3.Connection) -> datetime:
    from ..gold.dispute_queue import default_as_of

    return default_as_of(connection)


def _judge(name: str, value: dict[str, Any], reference: float, minimum: int) -> str:
    """'insufficient_volume', 'degraded' or 'ok' for one metric in one window."""
    if name == "recall":
        trials, successes = value["positives"], value["true_positives"]
    else:
        trials, successes = value["alerts"], value["true_positives"]
    if trials < minimum:
        return "insufficient_volume"
    _, upper = wilson_interval(successes, trials)
    return "degraded" if upper < reference else "ok"


def monitored_ids(split_path: Path | None = None) -> set[str]:
    """Rows the model never trained on: every split except train. Training rows are in-sample, so they
    say nothing about production behaviour. Validation and test rows are included (see the docstring)."""
    split = json.loads((split_path or ML_DIR / f"{SPLIT_VERSION}.json").read_text(encoding="utf-8"))
    return {txn for txn, name in split["assignments"].items() if name != "train"}


def assess(database_path: Path, reference: dict[str, Any], as_of: str | None = None,
           monitored: set[str] | None = None) -> dict[str, Any]:
    """Weekly windows, newest first, with each metric judged against the reference.

    monitored: the transaction IDs to judge (None = every labelled row). check() passes monitored_ids().
    """
    connection = store.connect(database_path)
    try:
        end_time = parse_utc(as_of) if as_of else _default_as_of(connection)
        windows = []
        for index in range(WINDOW_COUNT):
            end = end_time - timedelta(days=WINDOW_DAYS * index)
            start = end - timedelta(days=WINDOW_DAYS)
            rows = _labelled(connection, iso_utc(start), iso_utc(end), monitored)
            metrics = _metrics([(r["alert"], r["gt_fraud"]) for r in rows])
            judged = {
                "precision": _judge("precision", metrics, reference["precision"], MIN_ALERTS),
                "recall": _judge("recall", metrics, reference["recall"], MIN_POSITIVES),
            }
            statuses = set(judged.values())
            status = "degraded" if "degraded" in statuses else ("ok" if "ok" in statuses else "insufficient_volume")
            windows.append({
                "window_start": iso_utc(start), "window_end": iso_utc(end), **metrics,
                "precision_upper": round(wilson_interval(metrics["true_positives"], metrics["alerts"])[1], 4),
                "recall_upper": round(wilson_interval(metrics["true_positives"], metrics["positives"])[1], 4),
                "judgement": judged, "status": status,
            })
    finally:
        connection.close()
    latest = windows[0]
    return {
        "model_version": MODEL_VERSION,
        "reference": {"precision": reference["precision"], "recall": reference["recall"],
                      "rows": reference["rows"], "positives": reference["positives"], "alerts": reference["alerts"]},
        "as_of": iso_utc(end_time),
        "window_days": WINDOW_DAYS,
        "headline": ("alert" if latest["status"] == "degraded"
                     else "ok" if latest["status"] == "ok" else "insufficient_volume"),
        "windows": windows,
    }


def record_alerts(database_path: Path, result: dict[str, Any]) -> list[dict[str, Any]]:
    """Write one row per degraded metric in every window. Keyed by window and metric, so a replay
    writes nothing new, and a degradation found on a later check is still recorded."""
    connection = store.connect(database_path)
    recorded = []
    try:
        connection.executescript(DRIFT_SCHEMA)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        for window in result["windows"]:
            for metric in ("precision", "recall"):
                if window["judgement"][metric] != "degraded":
                    continue
                upper = window["precision_upper" if metric == "precision" else "recall_upper"]
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO drift_alerts (model_version, window_end, metric, value, reference, upper_bound, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (MODEL_VERSION, window["window_end"], metric, window[metric],
                     result["reference"][metric], upper, now),
                )
                if cursor.rowcount == 1:
                    recorded.append({"metric": metric, "window_end": window["window_end"], "value": window[metric]})
    finally:
        connection.close()
    return recorded


def check(database_path: Path, out_dir: Path = ML_DIR, as_of: str | None = None) -> dict[str, Any]:
    """Verify the frozen reference, assess the windows and record any degradation."""
    reference = load_reference(out_dir)
    result = assess(database_path, reference, as_of, monitored=monitored_ids())
    result["alerts_recorded"] = record_alerts(database_path, result)
    return result


def list_alerts(database_path: Path) -> list[dict[str, Any]]:
    connection = store.connect(database_path)
    try:
        connection.executescript(DRIFT_SCHEMA)
        rows = connection.execute(
            "SELECT model_version, window_end, metric, value, reference, upper_bound, created_at "
            "FROM drift_alerts ORDER BY window_end DESC, metric"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]
