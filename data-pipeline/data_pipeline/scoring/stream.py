"""Real-time scoring of live events (brief: real-time fraud scoring; failure: event backlog and catch-up).

How it stays equal to the batch scorer:
- Features are computed per transaction from its EARLIER history in the database, using the same
  definition (timestamp, txn_id) order and the same formula (features.feature_values) as the batch path.
  A late-arriving event is therefore scored correctly, with the history that existed when it is scored.
- The model is the frozen model_v2; predictions and reason codes use the same functions as batch.
- tests/test_stream_scoring.py checks streaming features and scores against the batch results row by row.

Limits (stated, not hidden):
- Scoring requires that no rule is active. rules_v2 has none, so this holds today. Active rules would
  need their own streaming hit computation, and the scorer refuses to run until then.
- Idempotent: a transaction is scored once per (rules_version, model_version), using the scores table's
  primary key and INSERT OR IGNORE. Replaying the same backlog writes nothing new.
- Latency is measured on this machine, single process, SQLite. It is not a throughput claim.
"""

import json
import math
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Mapping, Sequence

from ..build import DATABASE_PATH
from ..timeutils import parse_utc
from .features import feature_values
from .model import MODEL_PATH, predict_proba
from .rules import RULES_PATH, RULES_VERSION, LearnedRule, load_learned_rules
from .score import insert_score, reason_codes_for

ONE_HOUR = timedelta(hours=1)
ONE_DAY = timedelta(hours=24)

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_txn_card ON transactions(card_token)",
    "CREATE INDEX IF NOT EXISTS idx_txn_customer ON transactions(customer_id)",
    "CREATE INDEX IF NOT EXISTS idx_txn_device ON transactions(device_id)",
    "CREATE INDEX IF NOT EXISTS idx_txn_ip ON transactions(ip)",
)


def _history_rows(connection: sqlite3.Connection, row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every transaction that shares a card, customer, device or IP with this one (any time)."""
    return [dict(r) for r in connection.execute(
        """
        SELECT txn_id, timestamp, amount, card_token, customer_id, device_id, ip
        FROM transactions
        WHERE card_token = :card OR customer_id = :customer OR device_id = :device OR ip = :ip
        """,
        {"card": row["card_token"], "customer": row["customer_id"], "device": row["device_id"], "ip": row["ip"]},
    )]


def stream_features(connection: sqlite3.Connection, row: Mapping[str, Any]) -> tuple[float, ...]:
    """features_v1 for one stored transaction, from its earlier history only."""
    now = parse_utc(row["timestamp"])
    txn_id = row["txn_id"]
    earlier = []
    for other in _history_rows(connection, row):
        moment = parse_utc(other["timestamp"])
        if (moment, other["txn_id"]) < (now, txn_id):
            earlier.append({**other, "moment": moment})

    card_rows = [o for o in earlier if o["card_token"] == row["card_token"]]
    customer_rows = [o for o in earlier if o["customer_id"] == row["customer_id"]]
    device_rows = [o for o in earlier if o["device_id"] == row["device_id"]]
    ip_rows = [o for o in earlier if o["ip"] == row["ip"]]
    day_start = now - ONE_DAY
    hour_start = now - ONE_HOUR

    amounts = sorted(float(o["amount"]) for o in customer_rows)
    has_history = 1.0 if amounts else 0.0
    amount = float(row["amount"])
    vs_median = 0.0
    if amounts:
        middle = median(amounts)
        vs_median = math.log(amount / middle) if middle > 0 else 0.0

    return feature_values(
        amount=amount,
        method=str(row["payment_method"]),
        moment=now,
        has_history=has_history,
        vs_median=vs_median,
        card_1h=float(sum(1 for o in card_rows if o["moment"] > hour_start)),
        card_prior=float(len(card_rows)),
        customer_prior=float(len(customer_rows)),
        device_cards_24h=float(len({o["card_token"] for o in device_rows if o["moment"] > day_start})),
        ip_cards_24h=float(len({o["card_token"] for o in ip_rows if o["moment"] > day_start})),
        ip_txns_24h=float(sum(1 for o in ip_rows if o["moment"] > day_start)),
    )


def _ensure_indexes(connection: sqlite3.Connection) -> None:
    for statement in INDEXES:
        connection.execute(statement)
    connection.commit()


def _require_no_rules(rules: Sequence[LearnedRule]) -> None:
    if rules:
        raise ValueError("streaming scorer supports no active rules yet; the batch scorer must be used")


def alert_cutoff(connection: sqlite3.Connection, model_version: str) -> float | None:
    """Lowest score the latest batch run alerted on, so streamed rows use the same cutoff as batch."""
    row = connection.execute(
        """
        SELECT MIN(score) FROM scores WHERE alert = 1 AND model_version = ? AND rules_version = ?
          AND run_id = (SELECT run_id FROM scores WHERE model_version = ? AND rules_version = ?
                        ORDER BY scored_at DESC LIMIT 1)
        """,
        (model_version, RULES_VERSION, model_version, RULES_VERSION),
    ).fetchone()
    return None if row is None or row[0] is None else float(row[0])


def score_stored(
    connection: sqlite3.Connection, txn_id: str, model_document: Mapping[str, Any], rules: Sequence[LearnedRule]
) -> tuple[float, tuple[str, ...], tuple[float, ...]]:
    """Score one stored transaction. Returns (score, reason codes, feature values)."""
    _require_no_rules(rules)
    row = connection.execute("SELECT * FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone()
    if row is None:
        raise KeyError(txn_id)
    values = stream_features(connection, dict(row))
    probability = predict_proba(model_document, {txn_id: list(values)})[txn_id]
    codes = reason_codes_for(model_document, values, rules, [])
    return probability, codes, values


def score_pending(
    database_path: Path = DATABASE_PATH,
    model_document: Mapping[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Score every transaction that has no score for the current rules and model. Idempotent."""
    if model_document is None:
        model_document = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        _ensure_indexes(connection)
        rules = load_learned_rules(RULES_PATH)
        _require_no_rules(rules)
        cutoff = alert_cutoff(connection, model_document["model_version"])
        pending = [r["txn_id"] for r in connection.execute(
            """
            SELECT t.txn_id FROM transactions t
            WHERE NOT EXISTS (
                SELECT 1 FROM scores s WHERE s.txn_id = t.txn_id
                  AND s.rules_version = ? AND s.model_version = ?
            )
            ORDER BY t.timestamp, t.txn_id
            """,
            (RULES_VERSION, model_document["model_version"]),
        )]
        run = run_id or "stream-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        latencies: list[float] = []
        written = 0
        started = time.perf_counter()
        for txn_id in pending:
            t0 = time.perf_counter()
            score, codes, _ = score_stored(connection, txn_id, model_document, rules)
            scored_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            alert = 1 if cutoff is not None and score >= cutoff else 0
            written += 1 if insert_score(connection, {
                "txn_id": txn_id, "run_id": run, "rules_version": RULES_VERSION,
                "model_version": model_document["model_version"], "score": score,
                "alert": alert, "reason_codes": list(codes), "scored_at": scored_at,
            }) else 0
            latencies.append((time.perf_counter() - t0) * 1000)
        elapsed = time.perf_counter() - started
    finally:
        connection.close()
    latencies.sort()
    return {
        "run_id": run,
        "pending": len(pending),
        "written": written,
        "elapsed_seconds": round(elapsed, 3),
        "p50_ms": round(latencies[len(latencies) // 2], 3) if latencies else None,
        "p99_ms": round(latencies[min(len(latencies) - 1, int(len(latencies) * 0.99))], 3) if latencies else None,
    }
