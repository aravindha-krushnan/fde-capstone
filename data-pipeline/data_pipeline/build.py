"""Build the copilot database from the permanent seed and the live feed.

Locations (relative to the repository root):
    seed_data/seed-small/     permanent seed: raw files and their manifest
    database/copilot.sqlite3  the copilot database (committed)

Live events are pulled from the data_scripts_generator server (LIVE_SOURCE_URL).

Startup rule (prepare_database):
    database missing                      -> build it from the seed
    database built from another seed      -> rebuild it
    database matches the seed             -> reuse it
The seed's raw files are verified against their manifest before any of this.
A build goes to a temporary file and replaces the database only when it
has finished, so an interrupted build never leaves a half-written database.
"""

import hashlib
import json
import os
import sqlite3
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bronze.manifest import MANIFEST_NAME, verify_manifest
from .silver.database import initialize_database
from .silver.ingest import ingest_seed_sources
from .silver.writer import insert_entities_and_links, insert_transaction, set_metadata
from .timeutils import parse_utc

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_RUN = REPO_ROOT / "seed_data" / "seed-small"
DATABASE_PATH = REPO_ROOT / "database" / "copilot.sqlite3"
LIVE_SOURCE_URL = "http://127.0.0.1:8001"
LIVE_PATH = "/live/events"
FINGERPRINT_KEY = "seed_fingerprint"
EPOCH_KEY = "live_epoch"
CURSOR_KEY = "live_cursor"
FETCH_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class PrepareResult:
    action: str  # "reused", "built", or "rebuilt"
    document_counts: dict | None = None  # loaded and quarantined counts, when the database was built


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


def _stored_document_mode(database_path: Path) -> str:
    """Document mode a database was built with. Databases built before the mode was recorded used "records"."""
    connection = sqlite3.connect(database_path)
    try:
        row = connection.execute("SELECT value FROM metadata WHERE key = 'document_mode'").fetchone()
    except sqlite3.OperationalError:
        return "records"
    finally:
        connection.close()
    return row[0] if row else "records"


def prepare_database(
    seed_run: Path = SEED_RUN,
    database_path: Path = DATABASE_PATH,
    *,
    force: bool = False,
    document_mode: str = "extract",
    ocr=None,
) -> PrepareResult:
    problems = verify_manifest(seed_run)
    if problems:
        shown = "; ".join(problems[:5])
        raise ValueError(f"Seed data does not match its manifest: {shown}")

    fingerprint = seed_fingerprint(seed_run)
    if database_path.exists() and not force:
        if (
            _stored_fingerprint(database_path) == fingerprint
            and _stored_document_mode(database_path) == document_mode
        ):
            return PrepareResult("reused")
        action = "rebuilt"
    else:
        action = "rebuilt" if database_path.exists() else "built"

    meta = json.loads((seed_run / "manifest.json").read_text(encoding="utf-8"))
    database_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = database_path.with_name(database_path.name + ".tmp")
    if temporary.exists():
        temporary.unlink()
    counts = ingest_seed_sources(
        seed_run / "source",
        temporary,
        meta["profile"],
        int(meta["seed"]),
        parse_utc(meta["as_of"]),
        document_mode=document_mode,
        ocr=ocr,
    )
    connection = sqlite3.connect(temporary)
    try:
        set_metadata(connection, FINGERPRINT_KEY, fingerprint)
        connection.commit()
    finally:
        connection.close()
    os.replace(temporary, database_path)
    return PrepareResult(action, counts)


def _get_metadata(connection: sqlite3.Connection, key: str) -> str | None:
    row = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def fetch_live_page(base_url: str, after: int) -> dict[str, Any]:
    """Ask the generator for events at offsets >= after.

    Raises OSError (including URLError and timeouts) when the generator is not reachable.
    """
    url = f"{base_url.rstrip('/')}{LIVE_PATH}?after={after}"
    with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def sync_live_events(
    database_path: Path = DATABASE_PATH,
    base_url: str = LIVE_SOURCE_URL,
) -> int:
    """Pull live events the database does not have yet and return how many were added.

    The database stores the feed's epoch and the next offset to read. If the
    generator restarted (epoch changed), reading starts again from offset 0.
    Transaction IDs are unique, so repeated or overlapping pages are harmless.
    A row that fails validation raises ValueError and nothing is committed.
    The network is read before the database is touched.
    """
    connection = initialize_database(database_path)
    try:
        stored_epoch = _get_metadata(connection, EPOCH_KEY)
        cursor = int(_get_metadata(connection, CURSOR_KEY) or 0)
        page = fetch_live_page(base_url, cursor)
        if cursor and page["epoch"] != stored_epoch:
            page = fetch_live_page(base_url, 0)
        loaded = 0
        for row in page["events"]:
            if insert_transaction(connection, row):
                insert_entities_and_links(connection, [row])
                loaded += 1
        set_metadata(connection, EPOCH_KEY, page["epoch"])
        set_metadata(connection, CURSOR_KEY, str(page["next"]))
        connection.commit()
    finally:
        connection.close()
    return loaded
