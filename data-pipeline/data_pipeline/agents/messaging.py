"""Agent-to-agent messages between the fraud agent and the dispute agent (Requirement 2).

Flow for one confirmed fraud case:
1. An analyst records the decision through the gateway (decide_case). The decision and a pending
   `case_confirmed_fraud` message from fraud_triage to dispute are written in one transaction.
2. dispatch() delivers pending messages. The dispute handler writes one dispute_flags row for each
   open dispute on the case's transactions, and queues a `disputes_flagged` reply to fraud_triage.
3. The reply handler marks the original message acknowledged.

Guarantees and limits:
- Only the routes in ROUTES can carry a message. Any other sender, recipient or type is refused.
- A handler runs inside one transaction with its status update. A failure rolls back, so no partial
  flags are left. The message is marked failed and dispatch() retries it, up to MAX_ATTEMPTS.
- Replays are idempotent: each (case, type, sender, recipient) is stored once, and each flag has a
  primary key, so dispatching again writes nothing new.
- The dispute handler changes no dispute status or outcome. It writes only dispute_flags. A
  representment or refund still needs the approval workflow.
- Payloads hold IDs and counts only. Free text (the decision reason) is stored in case_decisions and
  is never copied into a message.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..gateway import store

MAX_ATTEMPTS = 3
DECISIONS = ("confirmed_fraud", "false_positive")

ROUTES = {
    ("fraud_triage", "dispute", "case_confirmed_fraud"),
    ("dispute", "fraud_triage", "disputes_flagged"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS case_decisions (
    case_id TEXT PRIMARY KEY CHECK (case_id GLOB 'CASE-*'),
    decision TEXT NOT NULL CHECK (decision IN ('confirmed_fraud', 'false_positive')),
    decided_by TEXT NOT NULL,
    reason TEXT NOT NULL,
    decided_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    msg_type TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    payload TEXT NOT NULL,
    reply_to INTEGER,
    status TEXT NOT NULL CHECK (status IN ('pending', 'delivered', 'failed', 'acknowledged')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (case_id, msg_type, sender, recipient)
);

CREATE TABLE IF NOT EXISTS dispute_flags (
    dispute_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    flag TEXT NOT NULL CHECK (flag IN ('linked_confirmed_fraud')),
    message_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (dispute_id, case_id, flag)
);
"""


class MessagingError(ValueError):
    """A message or decision was refused. The text is a fixed reason, never a data value."""


@dataclass(frozen=True)
class Message:
    message_id: int
    case_id: str
    msg_type: str
    sender: str
    recipient: str
    payload: dict[str, Any]
    attempts: int
    reply_to: int | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA)


def _connect(database_path: Path) -> sqlite3.Connection:
    connection = store.connect(database_path)
    ensure_schema(connection)
    return connection


def _check_route(sender: str, recipient: str, msg_type: str) -> None:
    if (sender, recipient, msg_type) not in ROUTES:
        raise MessagingError("message route is not allowed")


def publish(connection: sqlite3.Connection, case_id: str, msg_type: str, sender: str, recipient: str,
            payload: dict[str, Any], reply_to: int | None = None) -> int | None:
    """Queue one message. Returns its ID, or None if the same message was already queued (replay)."""
    _check_route(sender, recipient, msg_type)
    body = json.dumps(payload, sort_keys=True)
    now = _now()
    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO agent_messages
            (case_id, msg_type, sender, recipient, payload, reply_to, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (case_id, msg_type, sender, recipient, body, reply_to, now, now),
    )
    return cursor.lastrowid if cursor.rowcount == 1 else None


def record_decision(database_path: Path, case_id: str, decision: str, decided_by: str, reason: str) -> dict[str, Any]:
    """Store the analyst's decision once. A confirmed fraud decision queues the message to dispute."""
    if decision not in DECISIONS:
        raise MessagingError("unknown decision")
    connection = _connect(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("SELECT 1 FROM case_decisions WHERE case_id = ?", (case_id,)).fetchone():
                raise MessagingError("case already has a decision")
            connection.execute(
                "INSERT INTO case_decisions (case_id, decision, decided_by, reason, decided_at) VALUES (?, ?, ?, ?, ?)",
                (case_id, decision, decided_by, reason, _now()),
            )
            queued = None
            if decision == "confirmed_fraud":
                queued = publish(connection, case_id, "case_confirmed_fraud", "fraud_triage", "dispute",
                                 {"decision": decision})
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()
    return {"case_id": case_id, "decision": decision, "message_queued": queued is not None}


def _flag_disputes(connection: sqlite3.Connection, message: Message) -> None:
    """Dispute handler: flag open disputes on the case's transactions. Writes dispute_flags only."""
    rows = connection.execute(
        """
        SELECT d.dispute_id FROM disputes d
        JOIN case_members cm ON cm.txn_id = d.txn_id
        WHERE cm.case_id = ? AND d.status = 'open'
        ORDER BY d.dispute_id
        """,
        (message.case_id,),
    ).fetchall()
    for row in rows:
        connection.execute(
            """
            INSERT OR IGNORE INTO dispute_flags (dispute_id, case_id, flag, message_id, created_at)
            VALUES (?, ?, 'linked_confirmed_fraud', ?, ?)
            """,
            (row["dispute_id"], message.case_id, message.message_id, _now()),
        )
    publish(connection, message.case_id, "disputes_flagged", "dispute", "fraud_triage",
            {"flagged": len(rows)}, reply_to=message.message_id)


def _acknowledge(connection: sqlite3.Connection, message: Message) -> None:
    """Fraud handler: the dispute agent's reply arrived, so the message it answers is acknowledged."""
    if message.reply_to is None or not isinstance(message.payload.get("flagged"), int):
        raise MessagingError("reply has no flag count")
    connection.execute(
        "UPDATE agent_messages SET status = 'acknowledged', updated_at = ? WHERE message_id = ?",
        (_now(), message.reply_to),
    )


HANDLERS: dict[str, Callable[[sqlite3.Connection, Message], None]] = {
    "case_confirmed_fraud": _flag_disputes,
    "disputes_flagged": _acknowledge,
}


def _pending(connection: sqlite3.Connection) -> list[Message]:
    rows = connection.execute(
        """
        SELECT * FROM agent_messages
        WHERE status = 'pending' OR (status = 'failed' AND attempts < ?)
        ORDER BY message_id
        """,
        (MAX_ATTEMPTS,),
    ).fetchall()
    return [
        Message(row["message_id"], row["case_id"], row["msg_type"], row["sender"], row["recipient"],
                json.loads(row["payload"]), row["attempts"], row["reply_to"])
        for row in rows
    ]


def dispatch(database_path: Path, max_rounds: int = 5) -> dict[str, int]:
    """Deliver pending messages. Replies queued during a round are delivered in the next one."""
    delivered = failed = 0
    attempted: set[int] = set()  # One attempt per message per call; a failure waits for the next call.
    connection = _connect(database_path)
    try:
        for _ in range(max_rounds):
            messages = [m for m in _pending(connection) if m.message_id not in attempted]
            if not messages:
                break
            for message in messages:
                attempted.add(message.message_id)
                _check_route(message.sender, message.recipient, message.msg_type)
                connection.execute("BEGIN IMMEDIATE")
                try:
                    HANDLERS[message.msg_type](connection, message)
                    connection.execute(
                        """
                        UPDATE agent_messages SET status = 'delivered', attempts = attempts + 1,
                            updated_at = ?, last_error = NULL
                        WHERE message_id = ?
                        """,
                        (_now(), message.message_id),
                    )
                    connection.execute("COMMIT")
                    delivered += 1
                except Exception as error:
                    # Roll back the handler's writes. Only the error's class name is kept, not its text.
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    connection.execute(
                        "UPDATE agent_messages SET status = 'failed', attempts = attempts + 1, last_error = ?, "
                        "updated_at = ? WHERE message_id = ?",
                        (type(error).__name__, _now(), message.message_id),
                    )
                    failed += 1
    finally:
        connection.close()
    return {"delivered": delivered, "failed": failed}


def flags_for(connection: sqlite3.Connection, dispute_id: str) -> list[dict[str, str]]:
    ensure_schema(connection)
    rows = connection.execute(
        "SELECT flag, case_id FROM dispute_flags WHERE dispute_id = ? ORDER BY case_id, flag", (dispute_id,)
    ).fetchall()
    return [{"flag": row["flag"], "case_id": row["case_id"]} for row in rows]
