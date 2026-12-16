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
from .extract import extract_document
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


DOCUMENT_MODES = ("records", "extract")


def _ingest_document(
    connection,
    row: dict,
    seed_root: Path,
    ocr,
) -> str:
    """Extract one document from its file, reconcile it, and store it or quarantine it."""
    path = (seed_root / row["source_path"]).resolve()
    if not path.is_relative_to(seed_root.resolve()):
        connection.execute(
            "INSERT OR REPLACE INTO document_quarantine VALUES (?, ?, ?, ?, ?)",
            (row["document_id"], row["source_path"], "none", "path_outside_seed", None),
        )
        return "quarantined"
    result = extract_document(path, expected_text=row["text"], ocr=ocr)
    if result.status == "ok":
        insert_document(connection, {**row, "text": result.text}, row["source_path"])
        return "loaded"
    connection.execute(
        "INSERT OR REPLACE INTO document_quarantine VALUES (?, ?, ?, ?, ?)",
        (row["document_id"], row["source_path"], result.method, result.reason, result.similarity),
    )
    return "quarantined"


def ingest_seed_sources(
    source_dir: Path,
    database_path: Path,
    profile_name: str,
    seed: int,
    as_of: datetime,
    *,
    document_mode: str = "records",
    ocr=None,
) -> dict[str, int]:
    """Load a seed into silver.

    document_mode "records" (default, unchanged behaviour): documents come from the seed's
    pre-extracted text in document_records.jsonl.
    document_mode "extract": each document is read from its file and reconciled against that text.
    Documents that fail are quarantined with a reason, not loaded. Images need an OCR engine;
    without one they are quarantined as ocr_unavailable.
    """
    if document_mode not in DOCUMENT_MODES:
        raise ValueError(f"document_mode must be one of {DOCUMENT_MODES}")

    # Bronze gate runs before anything is written to silver.
    _check_bronze(source_dir.parent)

    transactions = tokenise_rows(read_transactions(source_dir))
    disputes = read_disputes(source_dir)
    device_events = tokenise_rows(read_jsonl(source_dir / "device_events.jsonl"))
    complaints = read_complaints(source_dir / "complaints")
    documents = read_jsonl(source_dir / "document_records.jsonl")

    counts = {"documents_loaded": 0, "documents_quarantined": 0}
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
            if document_mode == "records":
                insert_document(connection, row, row["source_path"])
                counts["documents_loaded"] += 1
            else:
                outcome = _ingest_document(connection, row, source_dir.parent, ocr)
                counts["documents_loaded" if outcome == "loaded" else "documents_quarantined"] += 1

        set_metadata(connection, "profile", profile_name)
        set_metadata(connection, "seed", str(seed))
        set_metadata(connection, "as_of", iso_utc(as_of))
        set_metadata(connection, "document_mode", document_mode)
        connection.commit()
    finally:
        connection.close()
    return counts
