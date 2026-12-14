"""Read bronze source files into plain row dictionaries.

Readers parse each source format and normalize obvious encoding differences
(JSON-in-CSV lists, blank labels). They do not validate or mask: that happens
in the silver layer before anything is written.
"""

import csv
import json
import xml.etree.ElementTree as ET
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from ..timeutils import iso_utc
from .schema import DISPUTE_FIELDS


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                rows.append(json.loads(line))
    return rows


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


def read_transactions(source_dir: Path) -> list[dict[str, Any]]:
    """Transactions from transactions.csv followed by transactions.jsonl."""
    rows = []
    with (source_dir / "transactions.csv").open(
        newline="", encoding="utf-8"
    ) as file:
        rows.extend(_normalize_transaction(row) for row in csv.DictReader(file))
    rows.extend(
        _normalize_transaction(source)
        for source in read_jsonl(source_dir / "transactions.jsonl")
    )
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


def read_disputes(source_dir: Path) -> list[dict[str, Any]]:
    """Disputes from disputes.csv followed by disputes.xml."""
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


def read_complaint(path: Path) -> dict[str, Any]:
    """One complaint from an .eml message or a header/body .txt file."""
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


def read_complaints(complaints_dir: Path) -> list[dict[str, Any]]:
    """Every .eml and .txt complaint in the folder, sorted by file name."""
    return [
        read_complaint(path)
        for path in sorted(complaints_dir.iterdir())
        if path.suffix.lower() in {".eml", ".txt"}
    ]
