"""Case-level check of the ring verdict against the ground-truth labels (evaluation only).

The agents never read gt_ring_id. This script does: it runs case review for every case on a temporary
copy of the database, then compares the ring verdict with a label taken from the members.

Label rule (fixed before the run): a case is a ring case when one gt_ring_id covers at least half of
its members. Otherwise it is not a ring case.

    python scripts/evaluate_ring_verdict.py [--db DB]
"""

import argparse
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.agents.orchestrator import review_case  # noqa: E402
from data_pipeline.build import DATABASE_PATH  # noqa: E402
from data_pipeline.gateway import store  # noqa: E402


def case_labels(database_path: Path) -> dict[str, tuple[str | None, int, int]]:
    """case_id -> (majority ring label or None, members with that label, members)."""
    connection = sqlite3.connect(database_path)
    try:
        rows = connection.execute(
            """
            SELECT cm.case_id, t.gt_ring_id FROM case_members cm
            JOIN transactions t ON t.txn_id = cm.txn_id
            """
        ).fetchall()
    finally:
        connection.close()
    grouped: dict[str, list[str | None]] = {}
    for case_id, ring in rows:
        grouped.setdefault(case_id, []).append(ring)
    labels = {}
    for case_id, members in grouped.items():
        ring, count = Counter(m for m in members if m is not None).most_common(1)[0] if any(members) else (None, 0)
        labels[case_id] = (ring if ring and count * 2 >= len(members) else None, count, len(members))
    return labels


def evaluate(database_path: Path = DATABASE_PATH) -> dict:
    work = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(database_path, work)
    store.grant_principal(work, "eval.analyst", "analyst")
    session = store.open_session(work, "eval.analyst")
    labels = case_labels(work)

    rows = []
    for case_id in sorted(labels):
        result = review_case(work, session, case_id)
        predicted = bool(result["verdict"]["ring_suspected"])
        label, count, members = labels[case_id]
        rows.append({"case_id": case_id, "predicted": predicted, "actual": label is not None,
                     "label": label, "label_members": f"{count}/{members}", "status": result["status"]})

    tp = sum(r["predicted"] and r["actual"] for r in rows)
    fp = sum(r["predicted"] and not r["actual"] for r in rows)
    fn = sum(not r["predicted"] and r["actual"] for r in rows)
    tn = sum(not r["predicted"] and not r["actual"] for r in rows)
    return {"rows": rows, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    args = parser.parse_args()
    report = evaluate(args.db)
    print(f"{'case_id':<24} {'predicted':<10} {'actual':<8} {'label':<10} {'label members':<14} status")
    for r in report["rows"]:
        print(f"{r['case_id']:<24} {str(r['predicted']):<10} {str(r['actual']):<8} "
              f"{str(r['label']):<10} {r['label_members']:<14} {r['status']}")
    print()
    print(f"TP={report['tp']} FP={report['fp']} FN={report['fn']} TN={report['tn']}")
    p, r = report["precision"], report["recall"]
    print(f"case precision={p:.2f}" if p is not None else "case precision=n/a",
          f"case recall={r:.2f}" if r is not None else "case recall=n/a")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
