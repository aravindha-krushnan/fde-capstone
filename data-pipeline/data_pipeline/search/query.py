"""Sanitised keyword search with metadata filters and citations (retrieval plan, Phase 3).

- The query is reduced to alphanumeric tokens. Each token is quoted, so FTS5 operators
  (AND, OR, NOT, *, :, quotes) in user input are plain words, never query syntax.
- Results are ranked by BM25 (lower raw score is better; the returned score is the negated value,
  so higher is better).
- Each result is a citation: source_id, chunk_no, character offsets and a masked snippet.
- A search with no matches returns status 'no_evidence', so callers can state insufficient
  evidence instead of treating an empty list as success.
- Authorization (authz.scope_clause) is applied in the same SQL statement as the filters.
"""

import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..build import DATABASE_PATH
from .authz import Principal, scope_clause

MAX_TOKENS = 20
MAX_RESULTS = 50
_TOKEN = re.compile(r"[A-Za-z0-9]{2,}")
SNIPPET_TOKENS = 16


@dataclass(frozen=True)
class Filters:
    merchant_id: str | None = None
    reason_code: str | None = None
    payment_method: str | None = None
    source_type: str | None = None
    date_from: str | None = None
    date_to: str | None = None

    def validated(self) -> "Filters":
        for value in (self.date_from, self.date_to):
            if value is not None:
                date.fromisoformat(value)
        return self


def sanitise_query(query: str) -> list[str]:
    """Alphanumeric tokens of at least two characters, lower-cased, at most MAX_TOKENS."""
    return [token.lower() for token in _TOKEN.findall(query or "")][:MAX_TOKENS]


def _match_expression(tokens: list[str]) -> str:
    return " OR ".join(f'"{token}"' for token in tokens)


def search(
    database_path: Path,
    query: str,
    principal: Principal,
    filters: Filters | None = None,
    k: int = 5,
) -> dict[str, Any]:
    """Return up to k cited chunks the principal may see, or status 'no_evidence'."""
    if not 1 <= k <= MAX_RESULTS:
        raise ValueError(f"k must be between 1 and {MAX_RESULTS}")
    filters = (filters or Filters()).validated()
    started = time.perf_counter()
    tokens = sanitise_query(query)
    requested_merchant = filters.merchant_id
    scope_sql, scope_params = scope_clause(principal, requested_merchant)

    if not tokens:
        return _result([], "no_terms", started)

    where_sql, params = filter_conditions(scope_sql, scope_params, filters)

    sql = f"""
        SELECT d.doc_id, d.source_type, d.source_id, d.chunk_no, d.char_start, d.char_end,
               d.merchant_id, d.reason_code, d.payment_method, d.event_date, d.txn_id, d.dispute_id,
               snippet(search_fts, 0, '<<', '>>', ' ... ', {SNIPPET_TOKENS}) AS excerpt,
               bm25(search_fts) AS raw_score
        FROM search_fts
        JOIN search_docs d ON d.rowid = search_fts.rowid
        WHERE search_fts MATCH ? AND {where_sql}
        ORDER BY raw_score ASC, d.doc_id ASC
        LIMIT ?
    """
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(sql, [_match_expression(tokens), *params, k]).fetchall()
    finally:
        connection.close()

    results = [format_result(row) for row in rows]
    return _result(results, "ok" if results else "no_evidence", started)


def filter_conditions(scope_sql: str, scope_params: list[object], filters: Filters) -> tuple[str, list[object]]:
    """Authorisation scope AND metadata filters, as one SQL condition. Used by keyword and vector search."""
    conditions = [scope_sql]
    params: list[object] = list(scope_params)
    for column, value in (
        ("d.merchant_id", filters.merchant_id),
        ("d.reason_code", filters.reason_code),
        ("d.payment_method", filters.payment_method),
        ("d.source_type", filters.source_type),
    ):
        if value is not None:
            conditions.append(f"{column} = ?")
            params.append(value)
    if filters.date_from is not None:
        conditions.append("d.event_date >= ?")
        params.append(filters.date_from)
    if filters.date_to is not None:
        conditions.append("d.event_date <= ?")
        params.append(filters.date_to)
    return " AND ".join(conditions), params


def format_result(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "doc_id": row["doc_id"],
        "source_type": row["source_type"],
        "citation": f"{row['source_id']} chunk {row['chunk_no']} [{row['char_start']}:{row['char_end']}]",
        "source_id": row["source_id"],
        "chunk_no": row["chunk_no"],
        "char_start": row["char_start"],
        "char_end": row["char_end"],
        "merchant_id": row["merchant_id"],
        "reason_code": row["reason_code"],
        "payment_method": row["payment_method"],
        "event_date": row["event_date"],
        "txn_id": row["txn_id"],
        "dispute_id": row["dispute_id"],
        "excerpt": row["excerpt"],
        "score": round(-row["raw_score"], 4),
    }


def _result(results: list[dict[str, Any]], status: str, started: float) -> dict[str, Any]:
    return {
        "status": status,
        "results": results,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }
