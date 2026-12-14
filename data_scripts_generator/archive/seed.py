"""Generate a seed run: bronze source files, then load them into silver.

Run layout (relative to output_dir):
    source/            bronze files (CSV, JSONL, XML, EML/TXT, PDF, PNG)
    copilot.sqlite3    silver database
    manifest.json      seed, as_of, and record counts
"""

import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any

from ..bronze.schema import DISPUTE_FIELDS, TRANSACTION_FIELDS
from ..silver.ingest import ingest_seed_sources
from ..timeutils import iso_utc
from .profiles import Profile
from .records import (
    build_complaints,
    build_device_events,
    build_disputes_and_evidence,
    build_policies,
    make_transaction,
)
from .writers import (
    write_complaint,
    write_csv,
    write_jsonl,
    write_pdf,
    write_scanned_image,
    write_xml_disputes,
)

GENERATOR_VERSION = "0.1.0"


def _check_inputs(profile: Profile, output_dir: Path) -> None:
    if profile.ring_count * profile.ring_members_per_ring > profile.transactions:
        raise ValueError("Fraud-ring members cannot exceed transaction count.")
    if profile.disputes > profile.transactions:
        raise ValueError("Dispute count cannot exceed transaction count.")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Output directory is not empty: {output_dir}")


def generate_seed(
    profile_name: str,
    profile: Profile,
    output_dir: Path,
    seed: int,
    as_of: datetime,
) -> dict[str, Any]:
    _check_inputs(profile, output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    source_dir = output_dir / "source"
    evidence_dir = source_dir / "evidence"
    policies_dir = source_dir / "policies"
    complaints_dir = source_dir / "complaints"
    for directory in (evidence_dir, policies_dir, complaints_dir):
        directory.mkdir(parents=True, exist_ok=True)

    # Build order matters: each builder draws from the same rng.
    transaction_rows = [
        make_transaction(index, profile, rng, as_of)
        for index in range(profile.transactions)
    ]
    disputes, evidence_documents = build_disputes_and_evidence(
        transaction_rows,
        profile.evidence_documents,
        profile.disputes,
        rng,
        as_of,
    )
    complaint_rows = build_complaints(transaction_rows, profile.complaints, rng, as_of)
    device_events = build_device_events(transaction_rows, profile.device_events, rng)
    policy_documents = build_policies(profile.policies, as_of)

    # Transactions and disputes are each split across two formats.
    split = (len(transaction_rows) + 1) // 2
    write_csv(source_dir / "transactions.csv", TRANSACTION_FIELDS, transaction_rows[:split])
    write_jsonl(source_dir / "transactions.jsonl", transaction_rows[split:])

    dispute_split = (len(disputes) + 1) // 2
    write_csv(source_dir / "disputes.csv", DISPUTE_FIELDS, disputes[:dispute_split])
    write_xml_disputes(source_dir / "disputes.xml", disputes[dispute_split:])

    for row in complaint_rows:
        write_complaint(complaints_dir, row)

    write_jsonl(source_dir / "device_events.jsonl", device_events)

    for document in evidence_documents:
        filename = f"{document['document_id']}.{document['format']}"
        path = evidence_dir / filename
        if document["format"] == "png":
            write_scanned_image(path, document["text"], seed + len(filename))
        else:
            write_pdf(path, document["text"])
        document["source_path"] = path.relative_to(output_dir).as_posix()

    for document in policy_documents:
        path = policies_dir / f"{document['document_id']}.pdf"
        write_pdf(path, document["text"])
        document["source_path"] = path.relative_to(output_dir).as_posix()

    write_jsonl(
        source_dir / "document_records.jsonl",
        evidence_documents + policy_documents,
    )

    ingest_seed_sources(
        source_dir,
        output_dir / "copilot.sqlite3",
        profile_name,
        seed,
        as_of,
    )

    manifest = {
        "profile": profile_name,
        "seed": seed,
        "as_of": iso_utc(as_of),
        "generator_version": GENERATOR_VERSION,
        "counts": {
            "transactions": len(transaction_rows),
            "transactions_csv": split,
            "transactions_jsonl": len(transaction_rows) - split,
            "fraud_rings": profile.ring_count,
            "ring_members_per_ring": profile.ring_members_per_ring,
            "disputes": len(disputes),
            "disputes_csv": dispute_split,
            "disputes_xml": len(disputes) - dispute_split,
            "complaints": len(complaint_rows),
            "complaints_eml": sum(
                row["source_format"] == "eml" for row in complaint_rows
            ),
            "complaints_text": sum(
                row["source_format"] == "text" for row in complaint_rows
            ),
            "device_events": len(device_events),
            "evidence_documents": len(evidence_documents),
            "policy_documents": profile.policies,
        },
        "scores": "Fraud scores and reason codes are populated by the scoring pipeline.",
        "sensitive_test_canaries": ["COMP-0000001", "EVID-000001"],
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest
