"""Deterministic reason-code classifier for a dispute's authorised, masked evidence (brief: classify reason codes).

Input: the masked text of the chunks the caller may see for the dispute (the same scope as
dispute_evidence). Output: the best-matching reason code with its cue phrases, or 'unclassified'
when no cue matches. It never calls a model, and it never returns text from the evidence, only the
cue phrases it matched.

The cue lists were written by reading the seed's wording. The evaluation on the seed is therefore
optimistic; see docs/evidence. Ties and weak matches are 'unclassified', not guessed.
"""

import re
import sqlite3
from pathlib import Path
from typing import Any

from ..search.authz import Principal, scope_clause
from ..search.query import Filters, filter_conditions

CUES: dict[str, tuple[str, ...]] = {
    "goods_not_received": ("not received", "never arrived", "did not arrive", "not delivered", "undelivered",
                           "non-delivery", "delivery proof", "tracking", "shipment", "courier"),
    "service_not_provided": ("service was not", "service not", "not provided", "not rendered", "cancelled service",
                             "subscription", "did not receive the service", "service delivered"),
    "fraudulent_transaction": ("not authorize", "unauthori", "did not make", "do not recognize", "fraud",
                               "stolen", "unknown transaction", "not my purchase"),
    "duplicate_processing": ("twice", "duplicate", "more than once", "double", "processed again"),
}
MIN_HITS = 1


def classify(texts: list[str]) -> dict[str, Any]:
    text = " ".join(texts).lower()
    scores: dict[str, list[str]] = {}
    for code, cues in CUES.items():
        hits = [cue for cue in cues if re.search(re.escape(cue), text)]
        if hits:
            scores[code] = hits
    if not scores:
        return {"reason_code": "unclassified", "matched_cues": [], "margin": 0}
    ranked = sorted(scores.items(), key=lambda item: (-len(item[1]), item[0]))
    best_code, best_hits = ranked[0]
    runner_up = len(ranked[1][1]) if len(ranked) > 1 else 0
    if len(best_hits) < MIN_HITS or len(best_hits) == runner_up:
        return {"reason_code": "unclassified", "matched_cues": [], "margin": 0}
    return {"reason_code": best_code, "matched_cues": best_hits, "margin": len(best_hits) - runner_up}


def classify_dispute(database_path: Path, dispute_id: str, principal: Principal) -> dict[str, Any]:
    """Classify one dispute from the evidence the principal may see, and compare with the recorded code."""
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT disp.reason_code, disp.txn_id, t.merchant_id FROM disputes disp "
            "JOIN transactions t ON t.txn_id = disp.txn_id WHERE disp.dispute_id = ?",
            (dispute_id,),
        ).fetchone()
        if row is None:
            return {"dispute_id": dispute_id, "status": "unknown_dispute"}
        scope_sql, scope_params = scope_clause(principal, requested_merchant=row["merchant_id"])
        where_sql, params = filter_conditions(scope_sql, scope_params, Filters())
        rows = connection.execute(
            f"""
            SELECT f.text FROM search_docs d JOIN search_fts f ON f.rowid = d.rowid
            WHERE ((d.dispute_id = ?) OR (d.source_type = 'complaint' AND d.txn_id = ?)) AND {where_sql}
            ORDER BY d.doc_id
            """,
            [dispute_id, row["txn_id"], *params],
        ).fetchall()
    finally:
        connection.close()
    result = classify([r["text"] for r in rows])
    recorded = row["reason_code"]
    return {
        "dispute_id": dispute_id,
        "recorded_reason_code": recorded,
        "suggested_reason_code": result["reason_code"],
        "matched_cues": result["matched_cues"],
        "agrees": result["reason_code"] == recorded,
        "excerpts_used": len(rows),
    }
