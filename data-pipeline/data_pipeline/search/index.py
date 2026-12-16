"""Build the FTS5 index from masked silver text (retrieval plan, Phases 2 and 5).

Tables:
- search_docs: one row per chunk, with metadata used for filters and authorization.
- search_fts: FTS5 table over the chunk text. Its rowid equals search_docs.rowid.

The build is a full rebuild in one transaction, so it is idempotent: the same silver data gives
the same rows and the same index_version. Text is masked again before chunking (defence in
depth), validated by SearchDocIn, and only written if every chunk passes.
"""

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..build import DATABASE_PATH
from ..silver.masking import mask_text
from . import vectors
from .chunker import DEFAULT_MAX_CHARS, chunk_text
from .models import SearchDocIn

INDEX_VERSION_KEY = "search_index_version"

SEARCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS search_docs (
    doc_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL CHECK (source_type IN ('merchant_evidence', 'risk_policy', 'complaint')),
    source_id TEXT NOT NULL,
    chunk_no INTEGER NOT NULL CHECK (chunk_no >= 0),
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL CHECK (char_end >= char_start),
    txn_id TEXT,
    dispute_id TEXT,
    merchant_id TEXT,
    reason_code TEXT,
    payment_method TEXT,
    event_date TEXT,
    visibility TEXT NOT NULL CHECK (visibility IN ('general', 'restricted')),
    index_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_search_docs_merchant ON search_docs(merchant_id);
CREATE INDEX IF NOT EXISTS idx_search_docs_dispute ON search_docs(dispute_id);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(text, tokenize = 'unicode61 remove_diacritics 2');
"""

_DOCUMENT_ROWS = """
SELECT d.document_id, d.document_type, d.received_at, d.txn_id, d.dispute_id,
       d.extracted_text_masked, t.merchant_id, t.payment_method, disp.reason_code
FROM documents d
LEFT JOIN transactions t ON t.txn_id = d.txn_id
LEFT JOIN disputes disp ON disp.dispute_id = d.dispute_id
ORDER BY d.document_id
"""

_COMPLAINT_ROWS = """
SELECT c.complaint_id, c.received_at, c.txn_id, c.subject, c.body_masked,
       t.merchant_id, t.payment_method,
       (SELECT disp.dispute_id FROM disputes disp WHERE disp.txn_id = c.txn_id
        ORDER BY disp.dispute_id LIMIT 1),
       (SELECT disp.reason_code FROM disputes disp WHERE disp.txn_id = c.txn_id
        ORDER BY disp.dispute_id LIMIT 1)
FROM complaints c
LEFT JOIN transactions t ON t.txn_id = c.txn_id
ORDER BY c.complaint_id
"""


def ensure_search_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(SEARCH_SCHEMA)
    vectors.ensure_vector_table(connection)
    connection.commit()


def _source_documents(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every source record as a dict of masked text and metadata. Not yet chunked."""
    sources: list[dict[str, Any]] = []
    for row in connection.execute(_DOCUMENT_ROWS):
        document_id, document_type, received_at, txn_id, dispute_id, text, merchant, method, reason = row
        sources.append(
            {
                "source_type": document_type,
                "source_id": document_id,
                "text": text,
                "txn_id": txn_id,
                "dispute_id": dispute_id,
                "merchant_id": merchant,
                "reason_code": reason,
                "payment_method": method,
                "event_date": received_at[:10] if received_at else None,
            }
        )
    for row in connection.execute(_COMPLAINT_ROWS):
        complaint_id, received_at, txn_id, subject, body, merchant, method, dispute_id, reason = row
        sources.append(
            {
                "source_type": "complaint",
                "source_id": complaint_id,
                "text": f"{subject}\n\n{body}",
                "txn_id": txn_id,
                "dispute_id": dispute_id,
                "merchant_id": merchant,
                "reason_code": reason,
                "payment_method": method,
                "event_date": received_at[:10] if received_at else None,
            }
        )
    return sources


def _index_version(sources: list[dict[str, Any]], max_chars: int) -> str:
    material = json.dumps(
        {"chunk_max_chars": max_chars, "sources": [(s["source_id"], s["text"]) for s in sources]},
        sort_keys=True,
    )
    return "idx_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def build_chunks(sources: list[dict[str, Any]], max_chars: int = DEFAULT_MAX_CHARS) -> tuple[str, list[SearchDocIn]]:
    """Validate every chunk. Raises if any chunk fails; returns the version and the valid rows."""
    version = _index_version(sources, max_chars)
    rows: list[SearchDocIn] = []
    for source in sources:
        masked = mask_text(source["text"])
        for chunk in chunk_text(masked, max_chars):
            rows.append(
                SearchDocIn(
                    doc_id=f"{source['source_id']}#{chunk.chunk_no:03d}",
                    source_type=source["source_type"],
                    source_id=source["source_id"],
                    chunk_no=chunk.chunk_no,
                    char_start=chunk.start,
                    char_end=chunk.end,
                    text=chunk.text,
                    txn_id=source["txn_id"],
                    dispute_id=source["dispute_id"],
                    merchant_id=source["merchant_id"],
                    reason_code=source["reason_code"],
                    payment_method=source["payment_method"],
                    event_date=source["event_date"],
                    visibility="general",
                    index_version=version,
                )
            )
    rows.sort(key=lambda r: r.doc_id)
    return version, rows


def rebuild_index(database_path: Path = DATABASE_PATH, max_chars: int = DEFAULT_MAX_CHARS) -> dict[str, Any]:
    """Rebuild the whole index from silver. All-or-nothing; returns counts and the version."""
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        ensure_search_tables(connection)
        sources = _source_documents(connection)
        version, rows = build_chunks(sources, max_chars)
        try:
            connection.execute("DELETE FROM search_fts")
            vectors.clear_vectors(connection)
            connection.execute("DELETE FROM search_docs")
            for number, row in enumerate(rows, start=1):
                connection.execute(
                    """
                    INSERT INTO search_docs (
                        rowid, doc_id, source_type, source_id, chunk_no, char_start, char_end,
                        txn_id, dispute_id, merchant_id, reason_code, payment_method,
                        event_date, visibility, index_version
                    ) VALUES (
                        :rowid, :doc_id, :source_type, :source_id, :chunk_no, :char_start, :char_end,
                        :txn_id, :dispute_id, :merchant_id, :reason_code, :payment_method,
                        :event_date, :visibility, :index_version
                    )
                    """,
                    {**row.model_dump(exclude={"text"}), "rowid": number},
                )
                connection.execute("INSERT INTO search_fts (rowid, text) VALUES (?, ?)", (number, row.text))
            vectors.write_vectors(connection, [(row.doc_id, row.text) for row in rows])
            connection.execute(
                "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (INDEX_VERSION_KEY, version)
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    finally:
        connection.close()
    return {
        "index_version": version,
        "chunks": len(rows),
        "sources": len(sources),
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
