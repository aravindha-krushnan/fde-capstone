"""Bronze -> silver: verify raw files, read them, and load validated rows."""

from .tokenize import tokenise_rows
from datetime import datetime
from pathlib import Path

from ..bronze.manifest import MANIFEST_NAME, verify_manifest, write_manifest
from ..bronze.readers import (
    read_complaints,
    read_disputes,
    read_jsonl,
    read_transactions,
)
from ..timeutils import iso_utc
from .database import initialize_database
from .writer import (
    insert_complaint,
    insert_device_events,
    insert_dispute,
    insert_document,
    insert_entities_and_links,
    insert_transaction,
    set_metadata,
)


def _check_bronze(run_dir: Path) -> None:
    """Record the raw files on first ingest; afterwards refuse changed files."""
    if (run_dir / MANIFEST_NAME).exists():
        problems = verify_manifest(run_dir)
        if problems:
            shown = "; ".join(problems[:5])
            raise ValueError(f"Bronze sources do not match their manifest: {shown}")
    else:
        write_manifest(run_dir)


def ingest_seed_sources(
    source_dir: Path,
    database_path: Path,
    profile_name: str,
    seed: int,
    as_of: datetime,
) -> None:
    # Bronze gate runs before anything is written to silver.
    _check_bronze(source_dir.parent)

    transactions = tokenise_rows(read_transactions(source_dir))
    disputes = read_disputes(source_dir)
    device_events = tokenise_rows(read_jsonl(source_dir / "device_events.jsonl"))
    complaints = read_complaints(source_dir / "complaints")
    documents = read_jsonl(source_dir / "document_records.jsonl")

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
            ).relative_to(source_dir.parent)
            insert_complaint(connection, row, source_path.as_posix())
        for row in documents:
            insert_document(connection, row, row["source_path"])

        set_metadata(connection, "profile", profile_name)
        set_metadata(connection, "seed", str(seed))
        set_metadata(connection, "as_of", iso_utc(as_of))
        connection.commit()
    finally:
        connection.close()
