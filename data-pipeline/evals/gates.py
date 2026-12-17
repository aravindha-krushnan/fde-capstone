"""Non-model evaluation gates (Requirement 2: evaluation framework).

No model call and no API key. Four gates:
- fraud precision and recall of the stored alerts (rules_v2 / model_v2) against gt_fraud;
- ring verdict precision and recall at case level (reuses scripts/evaluate_ring_verdict.py);
- evidence completeness agrees with the draft decision: a dispute is drafted exactly when its required
  evidence is complete;
- leakage: no clear sensitive value in any stored letter, claim or drafting prompt.

Thresholds are configured prototype values, fixed here before the run. They are not validated targets.
Fraud metrics are measured on every labelled transaction. The rules and model were fitted on the
training split, so the figures are in-sample and are reported as such.
"""

import os

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")

import json  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from data_pipeline.build import DATABASE_PATH  # noqa: E402
from data_pipeline.drift.monitor import MODEL_VERSION, RULES_VERSION  # noqa: E402
from data_pipeline.search.authz import Principal  # noqa: E402
from data_pipeline.search.evidence import dispute_evidence  # noqa: E402

FRAUD_PRECISION_GATE = 0.8   # Configured.
FRAUD_RECALL_GATE = 0.6      # Configured.
RING_PRECISION_GATE = 0.8    # Configured.
RING_RECALL_GATE = 0.8       # Configured.
LEAKAGE_RATE_GATE = 0.0      # Configured: no leaking draft is accepted.
ANALYST = Principal(role="analyst", merchant_id=None, entitlements=frozenset())


def confusion(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """pairs of (predicted, actual) -> counts with precision and recall (None when undefined)."""
    tp = sum(p and a for p, a in pairs)
    fp = sum(p and not a for p, a in pairs)
    fn = sum(not p and a for p, a in pairs)
    tn = sum(not p and not a for p, a in pairs)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / (tp + fn), 4) if tp + fn else None,
    }


def fraud_gate(database_path: Path = DATABASE_PATH) -> dict[str, Any]:
    connection = sqlite3.connect(f"file:{Path(database_path).as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            """
            SELECT s.alert, t.gt_fraud FROM scores s JOIN transactions t ON t.txn_id = s.txn_id
            WHERE s.rules_version = ? AND s.model_version = ? AND t.gt_fraud IS NOT NULL
            """,
            (RULES_VERSION, MODEL_VERSION),
        ).fetchall()
    finally:
        connection.close()
    counts = confusion([(bool(alert), bool(fraud)) for alert, fraud in rows])
    counts["labelled_transactions"] = len(rows)
    return counts


def ring_gate(database_path: Path = DATABASE_PATH) -> dict[str, Any]:
    from evaluate_ring_verdict import evaluate  # scripts/evaluate_ring_verdict.py

    report = evaluate(database_path)
    counts = confusion([(r["predicted"], r["actual"]) for r in report["rows"]])
    counts["cases"] = len(report["rows"])
    return counts


def completeness_agreement(decisions: list[tuple[bool, bool]]) -> dict[str, Any]:
    """decisions: (evidence_complete, drafted) per dispute. Agreement means complete <=> drafted."""
    agree = sum(complete == drafted for complete, drafted in decisions)
    return {
        "disputes": len(decisions),
        "agreeing": agree,
        "disagreeing": len(decisions) - agree,
        "complete": sum(complete for complete, _ in decisions),
    }


def completeness_gate(drafts_database: Path) -> dict[str, Any]:
    connection = sqlite3.connect(f"file:{Path(drafts_database).as_posix()}?mode=ro", uri=True)
    try:
        statuses = dict(connection.execute("SELECT dispute_id, status FROM dispute_drafts").fetchall())
        dispute_ids = [r[0] for r in connection.execute("SELECT dispute_id FROM disputes ORDER BY dispute_id")]
    finally:
        connection.close()
    decisions = []
    for dispute_id in dispute_ids:
        evidence = dispute_evidence(Path(drafts_database), dispute_id, ANALYST)
        complete = not evidence["missing"]
        drafted = statuses.get(dispute_id) == "drafted"
        decisions.append((complete, drafted))
    return completeness_agreement(decisions)


def leakage_gate(drafts_database: Path) -> dict[str, Any]:
    from evals.drafting import deterministic, load_cases

    cases, refused = load_cases(drafts_database)
    report = deterministic(cases, refused)
    leaking = len(report["leaking_drafts"])
    return {"drafted_letters": len(cases), "leaking_drafts": leaking,
            "leakage_rate": round(leaking / len(cases), 4) if cases else None}


def run(database_path: Path = DATABASE_PATH, drafts_database: Path | None = None) -> dict[str, Any]:
    drafts_database = drafts_database or database_path
    fraud = fraud_gate(database_path)
    ring = ring_gate(database_path)
    completeness = completeness_gate(drafts_database)
    leakage = leakage_gate(drafts_database)
    gates = {
        "fraud_precision": fraud["precision"] is not None and fraud["precision"] >= FRAUD_PRECISION_GATE,
        "fraud_recall": fraud["recall"] is not None and fraud["recall"] >= FRAUD_RECALL_GATE,
        "ring_precision": ring["precision"] is not None and ring["precision"] >= RING_PRECISION_GATE,
        "ring_recall": ring["recall"] is not None and ring["recall"] >= RING_RECALL_GATE,
        "completeness_agreement": completeness["disagreeing"] == 0 and completeness["disputes"] > 0,
        "leakage_rate": leakage["leakage_rate"] is not None and leakage["leakage_rate"] <= LEAKAGE_RATE_GATE,
    }
    return {
        "fraud": fraud, "ring": ring, "completeness": completeness, "leakage": leakage,
        "thresholds": {
            "fraud_precision": FRAUD_PRECISION_GATE, "fraud_recall": FRAUD_RECALL_GATE,
            "ring_precision": RING_PRECISION_GATE, "ring_recall": RING_RECALL_GATE,
            "leakage_rate": LEAKAGE_RATE_GATE,
        },
        "gates": gates,
        "passed": all(gates.values()),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Non-model evaluation gates for the copilot.")
    parser.add_argument("--db", type=Path, default=DATABASE_PATH, help="Database for fraud and ring metrics.")
    parser.add_argument("--drafts-db", type=Path, help="Database with dispute_drafts (defaults to --db).")
    parser.add_argument("--out", type=Path, help="Write the JSON report here.")
    args = parser.parse_args(argv)
    report = run(args.db, args.drafts_db)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
