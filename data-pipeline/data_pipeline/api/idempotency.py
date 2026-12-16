"""Idempotency for write routes (W7, requirement R10).

Contract, applied to every decision route (approve, reject, execute, reverse) and to the same
decisions when called through POST /v1/tools/<name>:

- The request needs an Idempotency-Key header (8 to 64 characters: letters, digits, _ or -).
- The key is scoped to a route (the path, which includes the action ID). A key is stored with a hash of
  the route and the body.
- First request: a 'pending' row is written before the action runs. If the action succeeds, the response
  is stored and the row becomes 'done'. If the action is refused, the pending row is released, so a
  corrected retry can run again. Refusals are not stored.
- Same key, same route and body, after success: the stored response is returned, with the header
  Idempotent-Replayed: true. The action is not run again. This also holds after a restart, because the
  rows are in SQLite.
- Same key with a different body or route: 422. A key is never reused for a different request.
- Same key while the first request is still pending: 409. Two identical requests produce one action.
- A stored response is checked by the leak gate before it is written. If the gate finds a sensitive
  value, the row becomes 'unstored' and replays are refused with 409, so no sensitive text is kept.

Known limit: if the process stops between the pending row and the response, the row stays 'pending'
and the key returns 409 until an operator clears it. Nothing is re-run automatically.
"""

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..gateway import store
from ..silver.masking import leak_findings

REPLAY_HEADER = "Idempotent-Replayed"

DDL = """
CREATE TABLE IF NOT EXISTS idempotency_keys (
    route TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'done', 'unstored')),
    status_code INTEGER,
    response TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (route, idem_key)
)
"""


@dataclass(frozen=True)
class Claim:
    """Outcome of claiming a key. state is 'new', 'replay', 'conflict', 'in_progress' or 'unstored'."""

    state: str
    status_code: int | None = None
    response: str | None = None


def request_hash(route: str, body: bytes) -> str:
    return hashlib.sha256(route.encode("utf-8") + b"\n" + body).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_table(database_path: Path) -> None:
    connection = store.connect(database_path)
    try:
        connection.execute(DDL)
        connection.commit()
    finally:
        connection.close()


def claim(database_path: Path, route: str, key: str, body: bytes) -> Claim:
    """Reserve the key for this request, or report what an earlier request left under it."""
    digest = request_hash(route, body)
    connection = store.connect(database_path)
    try:
        try:
            connection.execute(
                "INSERT INTO idempotency_keys (route, idem_key, request_hash, state, created_at) "
                "VALUES (?, ?, ?, 'pending', ?)",
                (route, key, digest, _now()),
            )
            connection.commit()
            return Claim("new")
        except sqlite3.IntegrityError:
            connection.rollback()
        row = connection.execute(
            "SELECT request_hash, state, status_code, response FROM idempotency_keys "
            "WHERE route = ? AND idem_key = ?",
            (route, key),
        ).fetchone()
        if row is None:
            return Claim("in_progress")
        if row["request_hash"] != digest:
            return Claim("conflict")
        if row["state"] == "done":
            return Claim("replay", row["status_code"], row["response"])
        if row["state"] == "unstored":
            return Claim("unstored")
        return Claim("in_progress")
    finally:
        connection.close()


def finish(database_path: Path, route: str, key: str, status_code: int, response: str) -> None:
    """Store the successful response, unless the leak gate finds a sensitive value in it."""
    state = "unstored" if leak_findings(response) else "done"
    connection = store.connect(database_path)
    try:
        connection.execute(
            "UPDATE idempotency_keys SET state = ?, status_code = ?, response = ? "
            "WHERE route = ? AND idem_key = ? AND state = 'pending'",
            (state, status_code, None if state == "unstored" else response, route, key),
        )
        connection.commit()
    finally:
        connection.close()


def release(database_path: Path, route: str, key: str) -> None:
    """Drop a pending claim after a refusal, so a corrected retry can run."""
    connection = store.connect(database_path)
    try:
        connection.execute(
            "DELETE FROM idempotency_keys WHERE route = ? AND idem_key = ? AND state = 'pending'",
            (route, key),
        )
        connection.commit()
    finally:
        connection.close()
