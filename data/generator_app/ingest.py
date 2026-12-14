import csv
import json
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from .schema import DISPUTE_FIELDS, iso_utc
from .storage import (
    initialize_database,
    insert_complaint,
    insert_device_events,
    insert_dispute,
    insert_document,
    insert_entities_and_links,
    insert_transaction,
    set_metadata,
)


def _normalize_transaction(source: dict[str, Any]) -> dict[str, Any]:
    row = dict(source)
    row["fraud_score"] = (
        float(row["fraud_score"]) if row.get("fraud_score") else None
    )
    row["reason_codes"] = json.loads(row.get("reason_codes") or "[]")
    label = row.get("gt_fraud")
    row["gt_fraud"] = int(label) if label not in (None, "") else None
    row["gt_ring_id"] = row.get("gt_ring_id") or None
    if not isinstance(row["reason_codes"], list):
        raise ValueError(f"reason_codes must be a JSON list for {row['txn_id']}")
    return row


def _read_transactions(source_dir: Path) -> list[dict[str, Any]]:
    rows = []
    with (source_dir / "transactions.csv").open(
        newline="", encoding="utf-8"
    ) as file:
        rows.extend(_normalize_transaction(row) for row in csv.DictReader(file))
    with (source_dir / "transactions.jsonl").open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                source = json.loads(line)
                rows.append(_normalize_transaction(source))
    return rows


def _normalize_dispute(source: dict[str, Any]) -> dict[str, Any]:
    row = dict(source)
    evidence_refs = row.get("evidence_refs", [])
    if isinstance(evidence_refs, str):
        evidence_refs = json.loads(evidence_refs or "[]")
    if not isinstance(evidence_refs, list):
        raise ValueError(f"evidence_refs must be a list for {row['dispute_id']}")
    row["evidence_refs"] = evidence_refs
    row["outcome"] = row.get("outcome") or ""
    return row


def _read_disputes(source_dir: Path) -> list[dict[str, Any]]:
    rows = []
    with (source_dir / "disputes.csv").open(
        newline="", encoding="utf-8"
    ) as file:
        rows.extend(_normalize_dispute(row) for row in csv.DictReader(file))

    root = ET.parse(source_dir / "disputes.xml").getroot()
    for item in root.findall("dispute"):
        row = {}
        for field in DISPUTE_FIELDS:
            if field == "evidence_refs":
                refs = item.find(field)
                row[field] = (
                    [node.text or "" for node in refs.findall("reference")]
                    if refs is not None
                    else []
                )
            else:
                child = item.find(field)
                row[field] = child.text if child is not None else ""
        rows.append(_normalize_dispute(row))
    return rows


def _read_complaint(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        received = parsedate_to_datetime(message["Date"])
        body = message.get_content()
        return {
            "complaint_id": message["X-Complaint-ID"],
            "received_at": iso_utc(received),
            "txn_id": message["X-Txn-ID"],
            "subject": str(message["Subject"]),
            "body": body,
            "source_format": "eml",
        }

    text = path.read_text(encoding="utf-8")
    headers, separator, body = text.partition("\n\n")
    if not separator:
        raise ValueError(f"Complaint text has no header/body separator: {path}")
    values = {}
    for line in headers.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            values[key.strip().lower()] = value.strip()
    return {
        "complaint_id": values["complaint-id"],
        "received_at": values["received-at"],
        "txn_id": values["transaction-id"],
        "subject": values["subject"],
        "body": body.strip(),
        "source_format": "text",
    }


def ingest_seed_sources(
    source_dir: Path,
    database_path: Path,
    profile_name: str,
    seed: int,
    as_of: datetime,
) -> None:
    transactions = _read_transactions(source_dir)
    disputes = _read_disputes(source_dir)
    device_events = []
    with (source_dir / "device_events.jsonl").open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                device_events.append(json.loads(line))

    complaints = [
        _read_complaint(path)
        for path in sorted((source_dir / "complaints").iterdir())
        if path.suffix.lower() in {".eml", ".txt"}
    ]

    documents = []
    with (source_dir / "document_records.jsonl").open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                documents.append(json.loads(line))

    connection = initialize_database(database_path)
    try:
        for row in transactions:
            insert_transaction(connection, row)
        insert_entities_and_links(connection, transactions)
        for row in disputes:
            insert_dispute(connection, row)

        for row in device_events:
            if not row.get("event_id") or not row.get("txn_id"):
                raise ValueError("Device event is missing its ID or transaction link.")
        insert_device_events(connection, device_events)

        for row in complaints:
            filename = (
                f"{row['complaint_id']}.{row['source_format']}"
                if row["source_format"] == "eml"
                else f"{row['complaint_id']}.txt"
            )
            source_path = (
                source_dir / "complaints" / filename
            ).relative_to(database_path.parent)
            insert_complaint(connection, row, source_path.as_posix())
        for row in documents:
            insert_document(connection, row, row["source_path"])

        set_metadata(connection, "profile", profile_name)
        set_metadata(connection, "seed", str(seed))
        set_metadata(connection, "as_of", iso_utc(as_of))
        connection.commit()
    finally:
        connection.close()
