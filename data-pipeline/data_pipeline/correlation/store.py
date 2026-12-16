"""Storage for cases: the `cases` and `case_members` tables in the silver database.

Writing rules:
- Every case is validated with CaseIn before any write. One invalid case writes nothing.
- The primary key is case_id, which is derived from the members and the policy. INSERT OR
  IGNORE means a replay keeps the first row and adds no members, so correlating twice
  writes nothing new.
- All rows of one run go in one transaction.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .graph import Case
from .models import CaseIn

CASES_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY CHECK (case_id GLOB 'CASE-*'),
    run_id TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    rules_version TEXT NOT NULL,
    model_version TEXT NOT NULL,
    member_count INTEGER NOT NULL CHECK (member_count >= 2),
    shared_entities TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_members (
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
    PRIMARY KEY (case_id, txn_id)
);

CREATE INDEX IF NOT EXISTS idx_case_members_txn
    ON case_members(txn_id);
"""


def ensure_cases_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(CASES_SCHEMA)
    connection.commit()


def write_cases(
    database_path: Path,
    cases: Sequence[Case],
    *,
    policy_version: str,
    rules_version: str,
    model_version: str,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Validate every case, then write them in one transaction. Returns counts."""
    now = datetime.now(timezone.utc)
    run = run_id or "corr-" + now.strftime("%Y%m%dT%H%M%SZ")
    models = [
        CaseIn(
            case_id=case.case_id,
            run_id=run,
            policy_version=policy_version,
            rules_version=rules_version,
            model_version=model_version,
            members=list(case.members),
            shared_entities=list(case.shared_entities),
            created_at=now,
        )
        for case in cases
    ]
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        ensure_cases_tables(connection)
        cases_written = members_written = 0
        try:
            for model in models:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO cases (
                        case_id, run_id, policy_version, rules_version, model_version,
                        member_count, shared_entities, status, created_at
                    ) VALUES (
                        :case_id, :run_id, :policy_version, :rules_version, :model_version,
                        :member_count, :shared_entities, :status, :created_at
                    )
                    """,
                    model.storage_row(),
                )
                if cursor.rowcount == 1:
                    cases_written += 1
                    for row in model.member_rows():
                        members_written += connection.execute(
                            "INSERT OR IGNORE INTO case_members (case_id, txn_id) VALUES (:case_id, :txn_id)",
                            row,
                        ).rowcount
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    finally:
        connection.close()
    return {"run_id": run, "cases_written": cases_written, "members_written": members_written}
