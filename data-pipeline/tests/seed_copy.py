"""Copies of the seed data for tests, without the live-sync rows.

The live database holds 14 `LIVE-` transactions from an earlier live sync, so it has 1014 rows, not the
1000 seed rows these tests were written against. Tests take a copy and delete those rows from the copy
only. The live database is never changed.
"""

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH  # noqa: E402

LIVE_PREFIX = "LIVE-%"


def seed_copy(directory: Path | None = None) -> Path:
    """Copy the database into `directory` (a new temporary folder if none) and drop its LIVE- rows."""
    folder = directory or Path(tempfile.mkdtemp())
    path = folder / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("DELETE FROM transactions WHERE txn_id LIKE ?", (LIVE_PREFIX,))
        connection.commit()
    finally:
        connection.close()
    return path
