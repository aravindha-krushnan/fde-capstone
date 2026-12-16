"""Writes validated scores to the silver `scores` table (scoring plan, Phase 5).

Rules for writing:
- Every row is validated with ScoreIn before any write. A batch with one invalid row
  writes nothing.
- The primary key is (txn_id, rules_version, model_version). INSERT OR IGNORE means a
  replay of the same scoring keeps the first row and does not duplicate it. A new
  rule or model version writes new rows, so earlier results stay for comparison.
"""

import sqlite3
from typing import Iterable, Mapping

from ..silver.database import ensure_scores_table
from .models import ScoreIn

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
