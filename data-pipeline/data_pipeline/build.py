"""Build the copilot database from the permanent seed and the live events.

Locations (relative to the repository root):
    seed_data/seed-small/       permanent seed: raw files and their manifest
    live_data/transactions.jsonl  live events written by data_scripts_generator
    database/copilot.sqlite3    the copilot database

Startup rule (prepare_database):
    database missing                      -> build it from the seed
    database built from another seed      -> rebuild it
    database matches the seed             -> reuse it
The seed's raw files are verified against their manifest before any of this.
A build goes to a temporary file first and replaces the database only when it
has finished, so an interrupted build never leaves a half-written database.
"""

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .bronze.manifest import MANIFEST_NAME, verify_manifest
from .silver.database import initialize_database
from .silver.ingest import ingest_seed_sources
from .silver.writer import insert_entities_and_links, insert_transaction, set_metadata
from .timeutils import parse_utc

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_RUN = REPO_ROOT / "seed_data" / "seed-small"
LIVE_FILE = REPO_ROOT / "live_data" / "transactions.jsonl"
DATABASE_PATH = REPO_ROOT / "database" / "copilot.sqlite3"
FINGERPRINT_KEY = "seed_fingerprint"


@dataclass(frozen=True)
class PrepareResult:
    action: str  # "reused", "built", or "rebuilt"


def seed_fingerprint(seed_run: Path = SEED_RUN) -> str:
    """SHA-256 of the seed's bronze manifest, which lists every raw file's hash."""
    return hashlib.sha256((seed_run / MANIFEST_NAME).read_bytes()).hexdigest()


def _stored_fingerprint(database_path: Path) -> str | None:
    connection = sqlite3.connect(database_path)
    try:
        row = connection.execute(
            "SELECT value FROM metadata WHERE key = ?", (FINGERPRINT_KEY,)
        ).fetchone()
    except sqlite3.OperationalError:
        return None  # not a copilot database
    finally:
        connection.close()
    return row[0] if row else None


def prepare_database(
    seed_run: Path = SEED_RUN,
    database_path: Path = DATABASE_PATH,
    *,
    force: bool = False,
) -> PrepareResult:
    problems = verify_manifest(seed_run)
    if problems:
        shown = "; ".join(problems[:5])
        raise ValueError(f"Seed data does not match its manifest: {shown}")

    fingerprint = seed_fingerprint(seed_run)
    if database_path.exists() and not force:
        if _stored_fingerprint(database_path) == fingerprint:
            return PrepareResult("reused")
        action = "rebuilt"
    else:
        action = "rebuilt" if database_path.exists() else "built"

    meta = json.loads((seed_run / "manifest.json").read_text(encoding="utf-8"))
    database_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = database_path.with_name(database_path.name + ".tmp")
    if temporary.exists():
        temporary.unlink()
    ingest_seed_sources(
        seed_run / "source",
        temporary,
        meta["profile"],
        int(meta["seed"]),
        parse_utc(meta["as_of"]),
    )
    connection = sqlite3.connect(temporary)
    try:
        set_metadata(connection, FINGERPRINT_KEY, fingerprint)
        connection.commit()
    finally:
        connection.close()
    os.replace(temporary, database_path)
    return PrepareResult(action)


def _read_live_rows(live_file: Path) -> list[dict]:
    lines = [line for line in live_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = []
    for index, line in enumerate(lines):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # The generator may be mid-write on the last line; skip only that one.
            if index == len(lines) - 1:
                break
            raise
    return rows


def sync_live_events(
    database_path: Path = DATABASE_PATH,
    live_file: Path = LIVE_FILE,
) -> int:
    """Load live events not yet in the database and return how many were added.

    Safe to repeat: transaction IDs are unique, so events already loaded are
    skipped. A row that fails validation stops the sync and nothing is committed.
    """
    if not live_file.is_file():
        return 0
    rows = _read_live_rows(live_file)
    connection = initialize_database(database_path)
    loaded = 0
    try:
        for row in rows:
            if insert_transaction(connection, row):
                insert_entities_and_links(connection, [row])
                loaded += 1
        connection.commit()
    finally:
        connection.close()
    return loaded
