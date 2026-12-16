"""Silver SQLite schema: tables, indexes, and the connection used to write them."""

import sqlite3
from pathlib import Path


SCORES_SCHEMA = """
CREATE TABLE IF NOT EXISTS scores (
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
    run_id TEXT NOT NULL,
    rules_version TEXT NOT NULL,
    model_version TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0 AND score <= 1),
    alert INTEGER NOT NULL CHECK (alert IN (0, 1)),
    reason_codes TEXT NOT NULL,
    scored_at TEXT NOT NULL,
    PRIMARY KEY (txn_id, rules_version, model_version)
);

CREATE INDEX IF NOT EXISTS idx_scores_run
    ON scores(run_id);
"""


def ensure_scores_table(connection: sqlite3.Connection) -> None:
    """Create the scores table if it is missing. Safe to call on every run."""
    connection.executescript(SCORES_SCHEMA)
    connection.commit()


def initialize_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS transactions (
            txn_id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            amount TEXT NOT NULL,
            currency TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            card_token TEXT NOT NULL,
            bin TEXT NOT NULL,
            last4 TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            ip TEXT NOT NULL,
            fraud_score REAL,
            reason_codes TEXT NOT NULL,
            gt_fraud INTEGER,
            gt_ring_id TEXT,
            source_transaction_type TEXT NOT NULL,
            source_system TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS disputes (
            dispute_id TEXT PRIMARY KEY,
            txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
            reason_code TEXT NOT NULL,
            received_at TEXT NOT NULL,
            due_at TEXT NOT NULL,
            evidence_refs TEXT NOT NULL,
            status TEXT NOT NULL,
            outcome TEXT,
            source_system TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS entities (
            entity_id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            attributes_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS entity_links (
            txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
            entity_id TEXT NOT NULL REFERENCES entities(entity_id),
            relationship_type TEXT NOT NULL,
            PRIMARY KEY (txn_id, entity_id, relationship_type)
        );

        CREATE TABLE IF NOT EXISTS device_events (
            event_id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            event_type TEXT NOT NULL,
            device_id TEXT NOT NULL,
            ip TEXT NOT NULL,
            txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
            source_system TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS complaints (
            complaint_id TEXT PRIMARY KEY,
            received_at TEXT NOT NULL,
            txn_id TEXT REFERENCES transactions(txn_id),
            subject TEXT NOT NULL,
            body_masked TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_format TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS documents (
            document_id TEXT PRIMARY KEY,
            document_type TEXT NOT NULL,
            received_at TEXT NOT NULL,
            txn_id TEXT REFERENCES transactions(txn_id),
            dispute_id TEXT REFERENCES disputes(dispute_id),
            source_path TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            extracted_text_masked TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS document_quarantine (
            document_id TEXT PRIMARY KEY,
            source_path TEXT NOT NULL,
            method TEXT NOT NULL,
            reason TEXT NOT NULL,
            similarity REAL
        );

        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_transactions_customer
            ON transactions(customer_id);
        CREATE INDEX IF NOT EXISTS idx_transactions_merchant
            ON transactions(merchant_id);
        CREATE INDEX IF NOT EXISTS idx_disputes_due_at
            ON disputes(due_at);
        CREATE INDEX IF NOT EXISTS idx_device_events_txn
            ON device_events(txn_id);
        CREATE INDEX IF NOT EXISTS idx_entity_links_entity
            ON entity_links(entity_id);
        """
    )
    connection.executescript(SCORES_SCHEMA)
    connection.commit()
    return connection
