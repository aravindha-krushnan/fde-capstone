"""Scoring: compute model scores and reason codes, and write them to the `scores` table.

Scoring plan, Phase 5 (writer) and Phase 6 (the `score` command).

Writing rules:
- Every row is validated with ScoreIn before any write. A batch with one invalid row
  writes nothing.
- The primary key is (txn_id, rules_version, model_version). INSERT OR IGNORE means a
  replay of the same scoring keeps the first row. A new rule or model version writes
  new rows, so earlier results stay for comparison.

Alert flag: within one run, the top ALERT_BUDGET share of transactions (by score, ties
broken by txn_id) gets alert = 1. The budget is applied to the run's own rows.

Reason codes: the codes of the rules that fired (none while rules_v2 is empty), then
the codes of the top positive feature pushes. A score with no positive push gets
NO_POSITIVE_DRIVER, so every score carries at least one reason code (FR-06).
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..build import DATABASE_PATH
from ..silver.database import ensure_scores_table
from .features import FeatureTable, build_feature_table
from .model import explain, model_matrix, predict_proba, verify_model
from .models import ScoreIn
from .rules import (
    LearnedRule,
    load_learned_rules,
    rule_matrix,
    verify_rules,
)
from .split import verify_split
from .versions import V2, ScoringVersion

ALERT_BUDGET = 0.25
NO_POSITIVE_DRIVER = "NO_POSITIVE_DRIVER"
TOP_FEATURES = 3

# Reason codes per feature, one for each side of its training mean. A code names the side
# the transaction is on (above or below the mean), so it is never a claim about a value the
# transaction does not have. The model's weight decides whether that side raises the score.
FEATURE_REASON_CODES: dict[str, tuple[str, str]] = {
    "log_amount": ("HIGH_AMOUNT", "LOW_AMOUNT"),
    "has_customer_history": ("CUSTOMER_HAS_HISTORY", "NO_CUSTOMER_HISTORY"),
    "amount_vs_customer_median_log": ("AMOUNT_ABOVE_CUSTOMER_MEDIAN", "AMOUNT_BELOW_CUSTOMER_MEDIAN"),
    "pm_card": ("CARD_PAYMENT", "NOT_CARD_PAYMENT"),
    "pm_netbanking": ("NETBANKING_PAYMENT", "NOT_NETBANKING_PAYMENT"),
    "pm_upi": ("UPI_PAYMENT", "NOT_UPI_PAYMENT"),
    "pm_wallet": ("WALLET_PAYMENT", "NOT_WALLET_PAYMENT"),
    "hour_utc_scaled": ("LATE_HOUR_UTC", "EARLY_HOUR_UTC"),
    "is_night_utc": ("NIGHT_TRANSACTION", "DAYTIME_TRANSACTION"),
    "card_txns_prior_1h": ("CARD_BURST_1H", "CARD_QUIET_1H"),
    "card_txns_prior_all": ("CARD_HISTORY_HIGH", "CARD_HISTORY_LOW"),
    "customer_txns_prior_all": ("CUSTOMER_HISTORY_HIGH", "CUSTOMER_HISTORY_LOW"),
    "device_cards_prior_24h": ("DEVICE_SHARED_BY_CARDS", "DEVICE_NOT_SHARED"),
    "ip_cards_prior_24h": ("IP_SHARED_BY_CARDS", "IP_NOT_SHARED"),
    "ip_txns_prior_24h": ("IP_ACTIVITY_HIGH_24H", "IP_ACTIVITY_LOW_24H"),
}

INSERT_SCORE = """
    INSERT OR IGNORE INTO scores (
        txn_id, run_id, rules_version, model_version,
        score, alert, reason_codes, scored_at
    ) VALUES (
        :txn_id, :run_id, :rules_version, :model_version,
        :score, :alert, :reason_codes, :scored_at
    )
"""


def insert_score(connection: sqlite3.Connection, row: Mapping[str, object]) -> bool:
    """Validate and insert one score. Returns True if a new row was written."""
    ensure_scores_table(connection)
    validated = ScoreIn.model_validate(dict(row))
    cursor = connection.execute(INSERT_SCORE, validated.storage_row())
    connection.commit()
    return cursor.rowcount == 1


def insert_scores(connection: sqlite3.Connection, rows: Iterable[Mapping[str, object]]) -> int:
    """Validate every row first, then insert them in one transaction. Returns rows written."""
    ensure_scores_table(connection)
    validated = [ScoreIn.model_validate(dict(row)).storage_row() for row in rows]
    written = 0
    try:
        for values in validated:
            cursor = connection.execute(INSERT_SCORE, values)
            written += cursor.rowcount
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        raise
    return written


@dataclass(frozen=True)
class Scored:
    txn_id: str
    score: float
    reason_codes: tuple[str, ...]


def reason_codes_for(
    document: Mapping[str, Any],
    values: Sequence[float],
    rules: Sequence[LearnedRule],
    hits: Sequence[int],
) -> tuple[str, ...]:
    """Rule codes that fired, then feature codes for the top positive pushes."""
    detail = explain(document, values, rules, hits, top_features=TOP_FEATURES)
    names = document["feature_names"]
    means = document["means"]
    scales = document["scales"]
    codes: list[str] = list(detail["rule_reason_codes"])
    for feature, _ in detail["top_feature_pushes"]:
        index = names.index(feature)
        above_mean = values[index] > means[index]
        above_code, below_code = FEATURE_REASON_CODES[feature]
        code = above_code if above_mean else below_code
        if code not in codes:
            codes.append(code)
    if not codes:
        codes.append(NO_POSITIVE_DRIVER)
    return tuple(codes)


def compute_scores(
    table: FeatureTable,
    document: Mapping[str, Any],
    rules: Sequence[LearnedRule],
) -> dict[str, Scored]:
    """Score every transaction in the feature table, with reason codes."""
    matrix = model_matrix(table, rules)
    hits = dict(zip(table.txn_ids, rule_matrix(table, rules)))
    scores = predict_proba(document, matrix)
    results: dict[str, Scored] = {}
    for txn_id in table.txn_ids:
        codes = reason_codes_for(document, matrix[txn_id], rules, hits[txn_id])
        results[txn_id] = Scored(txn_id=txn_id, score=scores[txn_id], reason_codes=codes)
    return results


def alert_set(scores: Mapping[str, float], budget: float = ALERT_BUDGET) -> set[str]:
    """The top `budget` share by score; ties broken by txn_id so the result is deterministic."""
    ranked = sorted(scores, key=lambda t: (-scores[t], t))
    count = round(budget * len(ranked))
    return set(ranked[:count])


def new_run_id(now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    return "run-" + moment.strftime("%Y%m%dT%H%M%SZ")


def run_score(
    database_path: Path = DATABASE_PATH,
    model_document: Mapping[str, Any] | None = None,
    rules: Sequence[LearnedRule] | None = None,
    run_id: str | None = None,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Score every transaction in silver and write the results. Verifies frozen inputs first."""
    if model_document is None:
        problems = (
            verify_split(database_path, version.split_path, version.split_hash_path, seed_run=version.seed_run)
            + verify_rules(database_path, version=version)
            + verify_model(database_path, version=version)
        )
        if problems:
            raise ValueError("frozen inputs do not verify; refusing to score: " + "; ".join(problems))
        model_document = json.loads(version.model_path.read_text(encoding="utf-8"))
    if rules is None:
        rules = load_learned_rules(version.rules_path)

    table = build_feature_table(database_path)
    results = compute_scores(table, model_document, rules)
    alerts = alert_set({t: r.score for t, r in results.items()})
    run = run_id or new_run_id()
    scored_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [
        {
            "txn_id": txn_id,
            "run_id": run,
            "rules_version": version.rules_version,
            "model_version": model_document["model_version"],
            "score": result.score,
            "alert": 1 if txn_id in alerts else 0,
            "reason_codes": list(result.reason_codes),
            "scored_at": scored_at,
        }
        for txn_id, result in results.items()
    ]
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        written = insert_scores(connection, rows)
    finally:
        connection.close()
    return {
        "run_id": run,
        "rows_scored": len(rows),
        "rows_written": written,
        "alerts": len(alerts),
        "model_version": model_document["model_version"],
        "rules_version": version.rules_version,
    }
