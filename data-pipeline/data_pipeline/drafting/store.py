"""Storage for draft attempts: the `dispute_drafts` table in the silver database.

Every attempt is recorded, including insufficient, refused and degraded attempts, so an analyst can
see why there is no letter. Rows are inserted, never updated.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

STATUSES = (
    "drafted",
    "insufficient",
    "insufficient_relevance",
    "refused",
    "llm_disabled",
    "llm_unavailable",
)

DRAFTS_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS dispute_drafts (
    draft_id TEXT PRIMARY KEY,
    dispute_id TEXT NOT NULL,
    txn_id TEXT,
    status TEXT NOT NULL CHECK (status IN ({", ".join(repr(s) for s in STATUSES)})),
    model TEXT,
    prompt_sha256 TEXT,
    letter TEXT,
    claims TEXT NOT NULL,
    missing TEXT NOT NULL,
    notes TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dispute_drafts_dispute ON dispute_drafts(dispute_id);
"""


def ensure_drafts_table(connection: sqlite3.Connection) -> None:
    connection.executescript(DRAFTS_SCHEMA)


def write_draft(database_path: Path, record: dict) -> str:
    draft_id = str(uuid.uuid4())
    connection = sqlite3.connect(database_path)
    try:
        ensure_drafts_table(connection)
        connection.execute(
            """
            INSERT INTO dispute_drafts (
                draft_id, dispute_id, txn_id, status, model, prompt_sha256, letter,
                claims, missing, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                record["dispute_id"],
                record.get("txn_id"),
                record["status"],
                record.get("model"),
                record.get("prompt_sha256"),
                record.get("letter"),
                json.dumps(record.get("claims", []), sort_keys=True),
                json.dumps(record.get("missing", [])),
                record.get("notes", ""),
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return draft_id
