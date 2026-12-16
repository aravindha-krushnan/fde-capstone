"""Compare keyword-only and hybrid retrieval on the golden set (W5 step 4). Read-only.

Usage: python scripts/compare_hybrid_retrieval.py [--db PATH] [--k 5]

Prints one markdown table. Recall is per dispute: expected evidence found in the top k, with the
same queries, filters and expected sets for both arms. The unfiltered control is keyword search
with no filters, as in evaluate_retrieval.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from data_pipeline.build import DATABASE_PATH  # noqa: E402
from data_pipeline.search.evaluate import evaluate_retrieval  # noqa: E402
from data_pipeline.search.hybrid import hybrid_search  # noqa: E402
from data_pipeline.search.query import search  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()

    keyword = evaluate_retrieval(args.db, k=args.k, retrieve=search)
    hybrid = evaluate_retrieval(args.db, k=args.k, retrieve=hybrid_search)

    print(f"Disputes: {keyword['disputes']}, k={args.k}")
    print()
    print("| Arm | Mean recall@k | Disputes with full recall | Mean search completeness | p50 ms | p95 ms |")
    print("|---|---|---|---|---|---|")
    for name, result in (("Keyword only", keyword), ("Hybrid", hybrid)):
        print(
            f"| {name} | {result['mean_recall_at_k']:.1%} | {result['disputes_with_full_recall']} / {result['disputes']} "
            f"| {result['mean_search_completeness']:.1%} | {result['latency_ms_p50']:.1f} | {result['latency_ms_p95']:.1f} |"
        )
    print()
    print(f"Unfiltered control (keyword, no filters): mean recall {keyword['control_mean_recall_at_k_no_filters']:.1%}")
    print(f"Missed by keyword: {keyword['disputes_missed']}")
    print(f"Missed by hybrid: {hybrid['disputes_missed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
