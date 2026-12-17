"""Evaluation of the fraud model on the validation and test splits (scoring plan, Phase 6).

Metrics are computed within the split being evaluated, at alert budgets of 10%, 20%,
25% and 30% of that split's rows. The headline is 25% (ADR-003).

- Validation can be evaluated as often as needed. It is used for reporting, not for
  choosing anything.
- The test split can be evaluated only with `final=True`. That is the one-time report.
  The first run is recorded in the metadata table. A second run is refused unless the
  caller passes `rerun=True`, and each rerun is appended to a log in the metadata table.
  Test results must never be used to choose rules, thresholds or the model.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..build import DATABASE_PATH
from ..silver.writer import set_metadata
from .features import build_feature_table
from .model import _labels_and_splits, verify_model
from .rules import load_learned_rules, verify_rules
from .score import alert_set, compute_scores
from .split import verify_split
from .versions import V2, ScoringVersion

EVALUATION_BUDGETS = (0.10, 0.20, 0.25, 0.30)
HEADLINE_BUDGET = 0.25
FINAL_KEY = "test_evaluation"
RERUN_KEY = "test_evaluation_reruns"
SETS = ("validation", "test")


class FinalEvaluationAlreadyRun(RuntimeError):
    """Raised when the one-time test evaluation is requested a second time without --rerun."""


def _ring_labels(database_path: Path) -> dict[str, str | None]:
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT txn_id, gt_ring_id FROM transactions WHERE gt_fraud IS NOT NULL"
        ).fetchall()
    finally:
        connection.close()
    return {txn: ring for txn, ring in rows}


def budget_metrics(
    scores: dict[str, float], labels: dict[str, int], budget: float
) -> tuple[dict[str, Any], set[str]]:
    """Alerts, fraud caught, precision and recall for one budget. Pure arithmetic.

    `scores` and `labels` must cover the same transactions (one split). Returns the
    metrics entry and the set of flagged transaction ids.
    """
    total_fraud = sum(labels[t] for t in scores)
    flagged = alert_set(scores, budget)
    caught = sum(labels[t] for t in flagged)
    entry = {
        "budget": budget,
        "alerts": len(flagged),
        "fraud_caught": caught,
        "precision": round(caught / len(flagged), 4) if flagged else 0.0,
        "recall": round(caught / total_fraud, 4) if total_fraud else 0.0,
    }
    return entry, flagged


def _verify_inputs(database_path: Path, version: ScoringVersion = V2) -> list[str]:
    return (
        verify_split(database_path, version.split_path, version.split_hash_path, seed_run=version.seed_run)
        + verify_rules(database_path, version=version)
        + verify_model(database_path, version=version)
    )


def evaluate_split(
    which: str,
    model_document: dict[str, Any],
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Metrics for one split. Nothing is written."""
    if which not in SETS:
        raise ValueError(f"unknown split {which!r}")
    if which == "test" and not version.allow_test_split:
        raise ValueError(f"the test split is not read for {version.rules_version} (ADR-014).")
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    table = build_feature_table(database_path)
    rules = load_learned_rules(rules_path)
    labels, assignment = _labels_and_splits(split_path, database_path, version.seed_run)
    rings = _ring_labels(database_path)

    results = compute_scores(table, model_document, rules)
    ids = [t for t in table.txn_ids if assignment.get(t) == which]
    scores = {t: results[t].score for t in ids}
    total_fraud = sum(labels[t] for t in ids)

    budgets: list[dict[str, Any]] = []
    headline: dict[str, Any] = {}
    for budget in EVALUATION_BUDGETS:
        entry, flagged = budget_metrics(scores, labels, budget)
        budgets.append(entry)
        if budget == HEADLINE_BUDGET:
            headline = {"flagged": flagged, **entry}

    flagged = headline["flagged"]
    ring_totals: dict[str, int] = {}
    ring_flagged: dict[str, int] = {}
    for txn in ids:
        ring = rings.get(txn)
        if ring:
            ring_totals[ring] = ring_totals.get(ring, 0) + 1
            if txn in flagged:
                ring_flagged[ring] = ring_flagged.get(ring, 0) + 1
    rings_summary = {
        ring: {
            "members": ring_totals[ring],
            "in_top_budget": ring_flagged.get(ring, 0),
        }
        for ring in sorted(ring_totals)
    }

    with_reason = sum(1 for t in flagged if results[t].reason_codes)
    return {
        "split": which,
        "rows": len(ids),
        "fraud": total_fraud,
        "headline_budget": HEADLINE_BUDGET,
        "headline": {k: v for k, v in headline.items() if k != "flagged"},
        "budgets": budgets,
        "rings": rings_summary,
        "flagged_with_reason_code": with_reason,
        "flagged_total": len(flagged),
    }


def run_evaluate(
    which: str,
    final: bool = False,
    rerun: bool = False,
    database_path: Path = DATABASE_PATH,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Verify the frozen inputs, evaluate one split, and record the one-time test run."""
    if which == "test" and not version.allow_test_split:
        raise ValueError(f"the test split is not read for {version.rules_version} (ADR-014).")
    if which == "test" and not final:
        raise ValueError("the test split is evaluated only with --final (one-time report).")
    problems = _verify_inputs(database_path, version)
    if problems:
        raise ValueError("frozen inputs do not verify; refusing to evaluate: " + "; ".join(problems))
    model_document = json.loads(version.model_path.read_text(encoding="utf-8"))

    recorded = None
    if which == "test":
        connection = sqlite3.connect(database_path)
        try:
            row = connection.execute("SELECT value FROM metadata WHERE key = ?", (FINAL_KEY,)).fetchone()
        finally:
            connection.close()
        if row is not None and not rerun:
            raise FinalEvaluationAlreadyRun(
                "the one-time test evaluation has already run. Use --rerun only if this is "
                "deliberate; the rerun will be logged."
            )
        recorded = row[0] if row else None

    result = evaluate_split(which, model_document, database_path, version=version)
    if which != "test":
        return result

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {
        "recorded_at": stamp,
        "model_version": model_document["model_version"],
        "rules_version": version.rules_version,
        "result": result,
    }
    connection = sqlite3.connect(database_path)
    try:
        if recorded is None:
            set_metadata(connection, FINAL_KEY, json.dumps(record, sort_keys=True))
        else:
            existing = connection.execute("SELECT value FROM metadata WHERE key = ?", (RERUN_KEY,)).fetchone()
            log = json.loads(existing[0]) if existing else []
            log.append(record)
            set_metadata(connection, RERUN_KEY, json.dumps(log, sort_keys=True))
        connection.commit()
    finally:
        connection.close()
    result["recorded"] = "first" if recorded is None else "rerun (logged)"
    return result
