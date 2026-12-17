"""Measure the dispute reason-code classifier against the recorded codes (Requirement 1, R4).

Read-only. For each database given, every dispute is classified from the evidence an analyst may see
(the same scope as the dispute workbench), and the suggestion is compared with the recorded reason code.
The classifier may answer 'unclassified'; that counts as an abstention, not as a wrong answer.

Usage (from data-pipeline/):
    python scripts/measure_classifier.py ../database/copilot.sqlite3 ../database/copilot-evidence-v2.sqlite3

Caveat carried into the evidence note: the cue lists were written by reading the seed wording, so
results on the seed are optimistic. This script measures; it does not tune.
"""

import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

from data_pipeline.drafting.reason_classifier import classify_dispute
from data_pipeline.search.authz import Principal

ANALYST = Principal(role="analyst")


def measure(database_path: Path) -> dict:
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        dispute_ids = [row[0] for row in connection.execute(
            "SELECT dispute_id FROM disputes ORDER BY dispute_id").fetchall()]
    finally:
        connection.close()

    results = [classify_dispute(database_path, dispute_id, ANALYST) for dispute_id in dispute_ids]
    labelled = [r for r in results if r.get("recorded_reason_code")]
    correct = sum(1 for r in labelled if r["agrees"])
    abstained = sum(1 for r in labelled if r["suggested_reason_code"] == "unclassified")
    wrong = len(labelled) - correct - abstained

    confusion: dict[str, Counter] = defaultdict(Counter)
    for r in labelled:
        confusion[r["recorded_reason_code"]][r["suggested_reason_code"]] += 1

    per_code = {}
    codes = sorted(set(confusion) | {c for row in confusion.values() for c in row})
    for code in codes:
        recorded_total = sum(confusion[code].values())
        suggested_total = sum(confusion[row][code] for row in confusion)
        hits = confusion[code][code]
        per_code[code] = {
            "recorded": recorded_total,
            "recall": round(hits / recorded_total, 4) if recorded_total else None,
            "precision": round(hits / suggested_total, 4) if suggested_total else None,
        }

    return {
        "database": database_path.name,
        "disputes": len(dispute_ids),
        "labelled": len(labelled),
        "correct": correct,
        "abstained_unclassified": abstained,
        "wrong": wrong,
        "accuracy": round(correct / len(labelled), 4) if labelled else None,
        "accuracy_when_answering": round(correct / (len(labelled) - abstained), 4)
        if len(labelled) - abstained else None,
        "per_code": per_code,
        "confusion": {code: dict(row) for code, row in confusion.items()},
    }


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    report = [measure(Path(arg).resolve()) for arg in argv]
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
