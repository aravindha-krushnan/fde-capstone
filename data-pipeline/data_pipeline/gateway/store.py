"""Principals, sessions and the access audit log (access control plan, What is built).

- A principal's role, merchant scope and entitlements are read from this table on every call. There
  is no cache, so a revocation applies to the next call.
- access_audit is append-only (triggers). It holds IDs, roles, tool names, outcomes and fixed reason
  strings only. Never card values, request identifiers or document text.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

ENTITLEMENTS = ("restricted_notes",)
ROLES = ("analyst", "support_agent", "merchant_user", "investigator", "approver", "senior_approver")

GATEWAY_SCHEMA = """
CREATE TABLE IF NOT EXISTS principals (
    principal_id TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    merchant_id TEXT,
    entitlements TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL REFERENCES principals(principal_id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS access_audit (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    principal_id TEXT,
    role TEXT,
    tool TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS access_audit_no_update BEFORE UPDATE ON access_audit
BEGIN
    SELECT RAISE(ABORT, 'access audit is append-only');
END;

CREATE TRIGGER IF NOT EXISTS access_audit_no_delete BEFORE DELETE ON access_audit
BEGIN
    SELECT RAISE(ABORT, 'access audit is append-only');
END;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path, isolation_level=None, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(GATEWAY_SCHEMA)
    return connection


def grant_principal(
    database_path: Path, principal_id: str, role: str, merchant_id: str | None = None, entitlements=()
) -> None:
    if role not in ROLES:
        raise ValueError("unknown role")
    unknown = set(entitlements) - set(ENTITLEMENTS)
    if unknown:
        raise ValueError("unknown entitlement")
    connection = connect(database_path)
    try:
        connection.execute(
            """
            INSERT INTO principals (principal_id, role, merchant_id, entitlements, active, updated_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(principal_id) DO UPDATE SET role = excluded.role, merchant_id = excluded.merchant_id,
                entitlements = excluded.entitlements, active = 1, updated_at = excluded.updated_at
            """,
            (principal_id, role, merchant_id, json.dumps(sorted(entitlements)), _now()),
        )
    finally:
        connection.close()


def revoke_principal(database_path: Path, principal_id: str) -> None:
    connection = connect(database_path)
    try:
        connection.execute(
            "UPDATE principals SET active = 0, updated_at = ? WHERE principal_id = ?", (_now(), principal_id)
        )
    finally:
        connection.close()


def revoke_entitlement(database_path: Path, principal_id: str, entitlement: str) -> None:
    connection = connect(database_path)
    try:
        row = connection.execute(
            "SELECT entitlements FROM principals WHERE principal_id = ?", (principal_id,)
        ).fetchone()
        if row is None:
            return
        remaining = [e for e in json.loads(row["entitlements"]) if e != entitlement]
        connection.execute(
            "UPDATE principals SET entitlements = ?, updated_at = ? WHERE principal_id = ?",
            (json.dumps(remaining), _now(), principal_id),
        )
    finally:
        connection.close()


def open_session(database_path: Path, principal_id: str) -> str:
    connection = connect(database_path)
    try:
        row = connection.execute(
            "SELECT active FROM principals WHERE principal_id = ?", (principal_id,)
        ).fetchone()
        if row is None or row["active"] != 1:
            raise PermissionError("principal is not active")
        session_id = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO sessions (session_id, principal_id, created_at) VALUES (?, ?, ?)",
            (session_id, principal_id, _now()),
        )
        return session_id
    finally:
        connection.close()


def audit(connection: sqlite3.Connection, principal_id, role, tool: str, outcome: str, reason: str) -> None:
    connection.execute(
        """
        INSERT INTO access_audit (principal_id, role, tool, outcome, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (principal_id, role, tool, outcome, reason, _now()),
    )
