"""Hybrid retrieval: keyword (FTS5/BM25) and local vector rankings fused with reciprocal rank fusion.

- Both rankings run over the same authorised, filtered candidate set (authz.scope_clause and
  query.filter_conditions), so a vector hit can never bypass a scope or visibility rule.
- Fusion: score = sum over rankings of 1 / (RRF_K + rank). Ties are broken by doc_id.
- Fallback: if the vector index cannot be read (VectorUnavailable), the response is keyword-only
  with degraded=True. The keyword results were already scoped and filtered, so the fallback adds no
  access.
- Each result says which ranking found it: 'keyword', 'vector' or 'both'.
"""

import sqlite3
from pathlib import Path
from typing import Any

from .authz import Principal, scope_clause
from .query import MAX_RESULTS, Filters, filter_conditions, format_result, search
from .vectors import VectorUnavailable, scored_candidates

RRF_K = 60
POOL = 50
EXCERPT_CHARS = 240


def hybrid_search(
    database_path: Path,
    query: str,
    principal: Principal,
    filters: Filters | None = None,
    k: int = 5,
) -> dict[str, Any]:
    if not 1 <= k <= MAX_RESULTS:
        raise ValueError(f"k must be between 1 and {MAX_RESULTS}")
    filters = (filters or Filters()).validated()

    keyword = search(database_path, query, principal, filters, k=POOL)
    if keyword["status"] == "no_terms":
        return {"status": "no_terms", "mode": "hybrid", "results": [], "elapsed_ms": keyword["elapsed_ms"]}

    scope_sql, scope_params = scope_clause(principal, filters.merchant_id)
    where_sql, params = filter_conditions(scope_sql, scope_params, filters)
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        try:
            vector_hits = scored_candidates(connection, where_sql, params, query, POOL)
        except VectorUnavailable:
            return _keyword_fallback(keyword, k)
        fused = _fuse(keyword["results"], vector_hits)
        by_id = {r["doc_id"]: r for r in keyword["results"]}
        by_id.update(_fetch_vector_only(connection, [doc_id for doc_id, _ in fused if doc_id not in by_id]))
    finally:
        connection.close()

    results = []
    for doc_id, score in fused[:k]:
        if doc_id not in by_id:
            continue
        row = dict(by_id[doc_id])
        row["score"] = round(score, 4)
        row["match"] = _match_kind(doc_id, keyword["results"], vector_hits)
        results.append(row)
    status = "ok" if results else "no_evidence"
    return {
        "status": status,
        "mode": "hybrid",
        "degraded": False,
        "results": results,
        "elapsed_ms": keyword["elapsed_ms"],
    }


def _keyword_fallback(keyword: dict[str, Any], k: int) -> dict[str, Any]:
    """Keyword-only answer used when the vector index cannot be read. Same ranking as keyword search."""
    results = []
    for rank, row in enumerate(keyword["results"][:k], start=1):
        item = dict(row)
        item["score"] = round(1.0 / (RRF_K + rank), 4)
        item["match"] = "keyword"
        results.append(item)
    status = "ok" if results else "no_evidence"
    return {
        "status": status,
        "mode": "hybrid",
        "degraded": True,
        "degraded_reason": "vector index unavailable; keyword results only",
        "results": results,
        "elapsed_ms": keyword["elapsed_ms"],
    }


def _fuse(keyword_results: list[dict[str, Any]], vector_hits: list[tuple[str, float]]) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rank, row in enumerate(keyword_results, start=1):
        scores[row["doc_id"]] = scores.get(row["doc_id"], 0.0) + 1.0 / (RRF_K + rank)
    for rank, (doc_id, _) in enumerate(vector_hits, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _match_kind(doc_id: str, keyword_results: list[dict[str, Any]], vector_hits: list[tuple[str, float]]) -> str:
    in_keyword = any(r["doc_id"] == doc_id for r in keyword_results)
    in_vector = any(d == doc_id for d, _ in vector_hits)
    if in_keyword and in_vector:
        return "both"
    return "keyword" if in_keyword else "vector"


def _fetch_vector_only(connection: sqlite3.Connection, doc_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Citation rows for chunks found only by the vector ranking. Excerpt is the masked chunk start."""
    if not doc_ids:
        return {}
    marks = ",".join("?" for _ in doc_ids)
    rows = connection.execute(
        f"""
        SELECT d.doc_id, d.source_type, d.source_id, d.chunk_no, d.char_start, d.char_end,
               d.merchant_id, d.reason_code, d.payment_method, d.event_date, d.txn_id, d.dispute_id,
               substr(f.text, 1, {EXCERPT_CHARS}) AS excerpt, 0.0 AS raw_score
        FROM search_docs d JOIN search_fts f ON f.rowid = d.rowid
        WHERE d.doc_id IN ({marks})
        """,
        doc_ids,
    ).fetchall()
    return {row["doc_id"]: format_result(row) for row in rows}
