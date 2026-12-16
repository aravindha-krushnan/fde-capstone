"""Action simulator: stands in for payout and refund systems (approval plan, Scope).

No money moves and no external system is called. The simulator keeps its own state tables, so
verification can read back what was done, and reversal can undo it. It runs on the caller's
connection, inside the workflow transaction.
"""

import sqlite3
from decimal import Decimal

SIMULATOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_merchant_controls (
    merchant_id TEXT PRIMARY KEY,
    payout_hold INTEGER NOT NULL CHECK (payout_hold IN (0, 1)),
    action_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sim_refunds (
    action_id TEXT PRIMARY KEY,
    txn_id TEXT NOT NULL,
    amount TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('issued', 'reversed')),
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sim_refunds_txn ON sim_refunds(txn_id);

CREATE TABLE IF NOT EXISTS sim_representments (
    action_id TEXT PRIMARY KEY,
    dispute_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    amount TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('submitted', 'withdrawn')),
    updated_at TEXT NOT NULL
);
"""


def ensure_simulator_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(SIMULATOR_SCHEMA)


def merchant_on_hold(connection: sqlite3.Connection, merchant_id: str) -> bool:
    row = connection.execute(
        "SELECT payout_hold FROM sim_merchant_controls WHERE merchant_id = ?", (merchant_id,)
    ).fetchone()
    return row is not None and row[0] == 1


def apply_payout_hold(connection: sqlite3.Connection, merchant_id: str, action_id: str, now: str) -> None:
    connection.execute(
        """
        INSERT INTO sim_merchant_controls (merchant_id, payout_hold, action_id, updated_at)
        VALUES (?, 1, ?, ?)
        ON CONFLICT(merchant_id) DO UPDATE SET payout_hold = 1, action_id = excluded.action_id,
            updated_at = excluded.updated_at
        """,
        (merchant_id, action_id, now),
    )


def release_payout_hold(connection: sqlite3.Connection, merchant_id: str, action_id: str, now: str) -> int:
    cursor = connection.execute(
        """
        UPDATE sim_merchant_controls SET payout_hold = 0, action_id = NULL, updated_at = ?
        WHERE merchant_id = ? AND action_id = ? AND payout_hold = 1
        """,
        (now, merchant_id, action_id),
    )
    return cursor.rowcount


def issued_refunds_total(connection: sqlite3.Connection, txn_id: str) -> Decimal:
    total = Decimal("0")
    for (amount,) in connection.execute(
        "SELECT amount FROM sim_refunds WHERE txn_id = ? AND status = 'issued'", (txn_id,)
    ):
        total += Decimal(amount)
    return total


def issue_refund(connection: sqlite3.Connection, action_id: str, txn_id: str, amount: Decimal, now: str) -> None:
    connection.execute(
        "INSERT INTO sim_refunds (action_id, txn_id, amount, status, updated_at) VALUES (?, ?, ?, 'issued', ?)",
        (action_id, txn_id, str(amount), now),
    )


def reverse_refund(connection: sqlite3.Connection, action_id: str, now: str) -> int:
    cursor = connection.execute(
        "UPDATE sim_refunds SET status = 'reversed', updated_at = ? WHERE action_id = ? AND status = 'issued'",
        (now, action_id),
    )
    return cursor.rowcount


def refund_state(connection: sqlite3.Connection, action_id: str) -> tuple[str, Decimal] | None:
    row = connection.execute(
        "SELECT status, amount FROM sim_refunds WHERE action_id = ?", (action_id,)
    ).fetchone()
    return None if row is None else (row[0], Decimal(row[1]))


def submit_representment(
    connection: sqlite3.Connection, action_id: str, dispute_id: str, draft_id: str, amount: Decimal, now: str
) -> None:
    connection.execute(
        """
        INSERT INTO sim_representments (action_id, dispute_id, draft_id, amount, status, updated_at)
        VALUES (?, ?, ?, ?, 'submitted', ?)
        """,
        (action_id, dispute_id, draft_id, str(amount), now),
    )


def withdraw_representment(connection: sqlite3.Connection, action_id: str, now: str) -> int:
    cursor = connection.execute(
        "UPDATE sim_representments SET status = 'withdrawn', updated_at = ? WHERE action_id = ? AND status = 'submitted'",
        (now, action_id),
    )
    return cursor.rowcount


def representment_state(connection: sqlite3.Connection, action_id: str) -> tuple[str, str] | None:
    row = connection.execute(
        "SELECT status, draft_id FROM sim_representments WHERE action_id = ?", (action_id,)
    ).fetchone()
    return None if row is None else (row[0], row[1])
