"""Validated, masked inserts into the silver tables.

Transactions and disputes pass through a Pydantic model first; free text is
masked before it is stored. A row that fails validation writes nothing.
"""

import json
import sqlite3
from typing import Any

from ..timeutils import iso_utc
from .masking import mask_text
from .models import DisputeIn, TransactionIn


def insert_transaction(connection: sqlite3.Connection, row: dict[str, Any]) -> bool:
    # Raises pydantic.ValidationError (a ValueError) before any write.
    record = TransactionIn.model_validate(row)
    values = (
        record.txn_id,
        iso_utc(record.timestamp),
        str(record.amount),
        record.currency,
        record.payment_method,
        record.card_token,
        record.bin,
        record.last4,
        record.customer_id,
        record.merchant_id,
        record.device_id,
        record.ip,
        record.fraud_score,
        json.dumps(record.reason_codes),
        record.gt_fraud,
        record.gt_ring_id,
        record.source_transaction_type,
        record.source_system,
        record.idempotency_key,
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
    # Raises pydantic.ValidationError (a ValueError) before any write.
    record = DisputeIn.model_validate(row)
    connection.execute(
        """
        INSERT OR IGNORE INTO disputes (
            dispute_id, txn_id, reason_code, received_at, due_at, evidence_refs,
            status, outcome, source_system
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record.dispute_id,
            record.txn_id,
            record.reason_code,
            iso_utc(record.received_at),
            iso_utc(record.due_at),
            json.dumps(record.evidence_refs),
            record.status,
            record.outcome,
            record.source_system,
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
