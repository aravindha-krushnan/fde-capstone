"""Golden-set evaluation of retrieval (retrieval plan, Phase 7; EV-03, EV-08).

Queries are built from each dispute's reason code, with a fixed phrase per reason. Expected
results are the merchant evidence chunks that carry the dispute's dispute_id. The dispute's
merchant and reason code are used as filters, as a copilot would use them. The query text never
includes the dispute ID, the labels, or any other answer key.

Reported with counts: recall at k (expected chunks found in the top k), search completeness
(required evidence types found in the top k), linked completeness (structural, from
dispute_evidence), and latency p50 and p95. Misses are listed, not hidden.
"""

import sqlite3
import statistics
from pathlib import Path
from typing import Any, Callable

from .authz import Principal
from .evidence import REQUIRED_EVIDENCE, dispute_evidence
from .query import Filters, search

GOLDEN_PHRASE: dict[str, str] = {
    "goods_not_received": "goods not received delivery",
    "service_not_provided": "service not provided",
    "fraudulent_transaction": "fraudulent transaction unauthorised",
    "duplicate_processing": "duplicate processing charged twice",
}


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round(fraction * (len(ordered) - 1))))
    return round(ordered[index], 2)


def evaluate_retrieval(
    database_path: Path,
    k: int = 5,
    principal: Principal | None = None,
    retrieve: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Golden-set recall. retrieve is the ranking under test (keyword search by default; pass
    hybrid_search to measure hybrid). The unfiltered control always uses keyword search."""
    principal = principal or Principal("analyst")
    retrieve = retrieve or search
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        disputes = connection.execute(
            """
            SELECT disp.dispute_id, disp.reason_code, t.merchant_id
            FROM disputes disp LEFT JOIN transactions t ON t.txn_id = disp.txn_id
            ORDER BY disp.dispute_id
            """
        ).fetchall()
        expected_by_dispute: dict[str, set[str]] = {}
        for dispute_id, doc_id in connection.execute(
            "SELECT dispute_id, doc_id FROM search_docs WHERE source_type = 'merchant_evidence' AND dispute_id IS NOT NULL"
        ):
            expected_by_dispute.setdefault(dispute_id, set()).add(doc_id)
    finally:
        connection.close()

    rows: list[dict[str, Any]] = []
    for dispute_id, reason, merchant in disputes:
        expected = expected_by_dispute.get(dispute_id, set())
        result = retrieve(
            database_path,
            GOLDEN_PHRASE[reason],
            principal,
            Filters(merchant_id=merchant, reason_code=reason),
            k=k,
        )
        found_ids = [hit["doc_id"] for hit in result["results"]]
        hit_expected = expected & set(found_ids)
        recall = len(hit_expected) / len(expected) if expected else 0.0
        # Control: the same query with no filters. Shows how much the filters, not the search, find.
        unfiltered = search(database_path, GOLDEN_PHRASE[reason], principal, Filters(), k=k)
        unfiltered_ids = {hit["doc_id"] for hit in unfiltered["results"]}
        control_recall = len(expected & unfiltered_ids) / len(expected) if expected else 0.0
        required = set(REQUIRED_EVIDENCE.get(reason, ()))
        found_types = {hit["source_type"] for hit in result["results"]}
        search_completeness = len(required & found_types) / len(required) if required else 1.0
        linked = dispute_evidence(database_path, dispute_id, principal)
        rows.append(
            {
                "dispute_id": dispute_id,
                "reason_code": reason,
                "expected": len(expected),
                "recall_at_k": recall,
                "control_recall_at_k": control_recall,
                "search_completeness": search_completeness,
                "linked_status": linked["status"],
                "latency_ms": result["elapsed_ms"],
            }
        )

    latencies = [row["latency_ms"] for row in rows]
    misses = [row["dispute_id"] for row in rows if row["recall_at_k"] < 1.0]
    per_reason = {}
    for reason in sorted({row["reason_code"] for row in rows}):
        subset = [row for row in rows if row["reason_code"] == reason]
        per_reason[reason] = {
            "disputes": len(subset),
            "mean_recall_at_k": round(statistics.mean(r["recall_at_k"] for r in subset), 4),
        }
    return {
        "k": k,
        "disputes": len(rows),
        "mean_recall_at_k": round(statistics.mean(r["recall_at_k"] for r in rows), 4) if rows else 0.0,
        "disputes_with_full_recall": len(rows) - len(misses),
        "disputes_missed": misses,
        "mean_search_completeness": round(statistics.mean(r["search_completeness"] for r in rows), 4) if rows else 0.0,
        "control_mean_recall_at_k_no_filters": round(statistics.mean(r["control_recall_at_k"] for r in rows), 4) if rows else 0.0,
        "control_disputes_full_recall_no_filters": sum(1 for r in rows if r["control_recall_at_k"] == 1.0),
        "linked_complete": sum(1 for r in rows if r["linked_status"] == "complete"),
        "linked_insufficient": sum(1 for r in rows if r["linked_status"] == "insufficient"),
        "per_reason": per_reason,
        "latency_ms_p50": _percentile(latencies, 0.50) if latencies else 0.0,
        "latency_ms_p95": _percentile(latencies, 0.95) if latencies else 0.0,
        "rows": rows,
    }
