import json
import re
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


PAN_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)


def mask_text(text: str) -> str:
    text = PAN_PATTERN.sub("[MASKED_PAN]", text)
    return EMAIL_PATTERN.sub("[MASKED_EMAIL]", text)


def validate_transaction(row: dict[str, Any]) -> None:
    required = (
        "txn_id",
        "timestamp",
        "amount",
        "currency",
        "payment_method",
        "card_token",
        "bin",
        "last4",
        "customer_id",
        "merchant_id",
        "device_id",
        "ip",
        "source_transaction_type",
    )
    missing = [field for field in required if not row.get(field)]
    if missing:
        raise ValueError(f"Transaction is missing required fields: {missing}")
    try:
        amount = Decimal(str(row["amount"]))
    except InvalidOperation as error:
        raise ValueError("Transaction amount must be a decimal value.") from error
    if amount <= 0:
        raise ValueError("Transaction amount must be greater than zero.")
    try:
        timestamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Transaction timestamp must be ISO-8601.") from error
    if timestamp.tzinfo is None:
        raise ValueError("Transaction timestamp must include a timezone.")
    if row["payment_method"] not in {"card", "upi", "wallet", "netbanking"}:
        raise ValueError(f"Unsupported payment method: {row['payment_method']}")
    if PAN_PATTERN.search(str(row["card_token"])):
        raise ValueError("Card token must not contain a PAN-shaped value.")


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
    connection.commit()
    return connection


def insert_transaction(connection: sqlite3.Connection, row: dict[str, Any]) -> bool:
    validate_transaction(row)
    values = (
        row["txn_id"],
        row["timestamp"],
        str(row["amount"]),
        row["currency"],
        row["payment_method"],
        row["card_token"],
        row["bin"],
        row["last4"],
        row["customer_id"],
        row["merchant_id"],
        row["device_id"],
        row["ip"],
        row.get("fraud_score") if row.get("fraud_score") != "" else None,
        json.dumps(row.get("reason_codes", [])),
        row.get("gt_fraud"),
        row.get("gt_ring_id") or None,
        row["source_transaction_type"],
        row.get("source_system", "synthetic_payment_simulator"),
        row.get("idempotency_key", row["txn_id"]),
    )
    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO transactions (
            txn_id, timestamp, amount, currency, payment_method, card_token,
            bin, last4, customer_id, merchant_id, device_id, ip, fraud_score,
            reason_codes, gt_fraud, gt_ring_id, source_transaction_type,
            source_system, idempotency_key
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        values,
    )
    return cursor.rowcount == 1


def insert_dispute(connection: sqlite3.Connection, row: dict[str, Any]) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO disputes (
            dispute_id, txn_id, reason_code, received_at, due_at, evidence_refs,
            status, outcome, source_system
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["dispute_id"],
            row["txn_id"],
            row["reason_code"],
            row["received_at"],
            row["due_at"],
            json.dumps(row["evidence_refs"]),
            row["status"],
            row.get("outcome") or None,
            row.get("source_system", "synthetic_dispute_simulator"),
        ),
    )


def insert_entities_and_links(
    connection: sqlite3.Connection, transactions: list[dict[str, Any]]
) -> None:
    entities: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    links: list[tuple[str, str, str]] = []
    for row in transactions:
        identifiers = (
            (row["customer_id"], "customer", {}),
            (row["merchant_id"], "merchant", {}),
            (
                row["card_token"],
                "card",
                {"bin": row["bin"], "last4": row["last4"]},
            ),
            (row["device_id"], "device", {}),
            (row["ip"], "network", {}),
        )
        for entity_id, entity_type, attributes in identifiers:
            entities.setdefault((entity_id, entity_type), (entity_type, attributes))
            links.append((row["txn_id"], entity_id, entity_type))

    connection.executemany(
        """
        INSERT OR IGNORE INTO entities (entity_id, entity_type, attributes_json)
        VALUES (?, ?, ?)
        """,
        [
            (entity_id, entity_type, json.dumps(attributes))
            for (entity_id, entity_type), (entity_type, attributes) in entities.items()
        ],
    )
    connection.executemany(
        """
        INSERT OR IGNORE INTO entity_links (txn_id, entity_id, relationship_type)
        VALUES (?, ?, ?)
        """,
        links,
    )





def insert_complaint(
    connection: sqlite3.Connection,
    row: dict[str, Any],
    source_path: str,
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO complaints (
            complaint_id, received_at, txn_id, subject, body_masked, source_path,
            source_format
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["complaint_id"],
            row["received_at"],
            row.get("txn_id"),
            row["subject"],
            mask_text(row["body"]),
            source_path,
            row["source_format"],
        ),
    )


def insert_document(
    connection: sqlite3.Connection,
    row: dict[str, Any],
    source_path: str,
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO documents (
            document_id, document_type, received_at, txn_id, dispute_id,
            source_path, content_hash, extracted_text_masked
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["document_id"],
            row["document_type"],
            row["received_at"],
            row.get("txn_id"),
            row.get("dispute_id"),
            source_path,
            row["content_hash"],
            mask_text(row["text"]),
        ),
    )


def insert_device_events(
    connection: sqlite3.Connection, rows: list[dict[str, Any]]
) -> None:
    connection.executemany(
        """
        INSERT OR IGNORE INTO device_events (
            event_id, timestamp, event_type, device_id, ip, txn_id, source_system
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["event_id"],
                row["timestamp"],
                row["event_type"],
                row["device_id"],
                row["ip"],
                row["txn_id"],
                row.get("source_system", "synthetic_gateway_simulator"),
            )
            for row in rows
        ],
    )


def set_metadata(connection: sqlite3.Connection, key: str, value: str) -> None:
    connection.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
        (key, value),
    )
