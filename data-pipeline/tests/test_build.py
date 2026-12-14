import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

# Run from any folder: data-pipeline and the repo root (for the generator).
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from data_pipeline.build import (
    FINGERPRINT_KEY,
    prepare_database,
    seed_fingerprint,
    sync_live_events,
)
from data_pipeline.silver.database import initialize_database
from data_scripts_generator.live import stream_live_transactions

PERMANENT_SEED = ROOT / "seed_data" / "seed-small"


def _count(database: Path, table: str = "transactions") -> int:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        connection.close()


def _set_fingerprint(database: Path, value: str) -> None:
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "UPDATE metadata SET value = ? WHERE key = ?", (value, FINGERPRINT_KEY)
        )
        connection.commit()
    finally:
        connection.close()


class BuildTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        base = Path(self._temporary.name)
        self.seed = base / "seed"
        shutil.copytree(PERMANENT_SEED, self.seed)
        self.database = base / "database" / "copilot.sqlite3"
        self.live_dir = base / "live"

    def tearDown(self):
        self._temporary.cleanup()

    def test_builds_once_then_reuses(self):
        self.assertEqual(prepare_database(self.seed, self.database).action, "built")
        self.assertEqual(_count(self.database), 1000)
        self.assertEqual(prepare_database(self.seed, self.database).action, "reused")
        self.assertFalse(self.database.with_name("copilot.sqlite3.tmp").exists())

    def test_stored_fingerprint_matches_the_seed(self):
        prepare_database(self.seed, self.database)
        connection = sqlite3.connect(self.database)
        try:
            stored = connection.execute(
                "SELECT value FROM metadata WHERE key = ?", (FINGERPRINT_KEY,)
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(stored, seed_fingerprint(self.seed))

    def test_rebuilds_when_database_belongs_to_another_seed(self):
        prepare_database(self.seed, self.database)
        _set_fingerprint(self.database, "another-seed")
        self.assertEqual(prepare_database(self.seed, self.database).action, "rebuilt")
        self.assertEqual(prepare_database(self.seed, self.database).action, "reused")

    def test_rebuilds_a_database_with_no_fingerprint(self):
        self.database.parent.mkdir(parents=True)
        initialize_database(self.database).close()
        self.assertEqual(prepare_database(self.seed, self.database).action, "rebuilt")
        self.assertEqual(_count(self.database), 1000)

    def test_force_rebuilds_even_when_matching(self):
        prepare_database(self.seed, self.database)
        self.assertEqual(
            prepare_database(self.seed, self.database, force=True).action, "rebuilt"
        )

    def test_changed_seed_is_refused_and_database_is_left_alone(self):
        prepare_database(self.seed, self.database)
        disputes = self.seed / "source" / "disputes.csv"
        disputes.write_bytes(disputes.read_bytes() + b"\n")
        with self.assertRaises(ValueError) as context:
            prepare_database(self.seed, self.database)
        self.assertIn("changed: disputes.csv", str(context.exception))
        self.assertEqual(_count(self.database), 1000)

    def test_live_events_from_the_generator_load_once(self):
        prepare_database(self.seed, self.database)
        stream_live_transactions(self.live_dir, count=3, interval_seconds=0.0, seed=7)
        live_file = self.live_dir / "transactions.jsonl"
        self.assertEqual(sync_live_events(self.database, live_file), 3)
        self.assertEqual(sync_live_events(self.database, live_file), 0)
        self.assertEqual(_count(self.database), 1003)

    def test_partial_last_line_is_skipped_until_complete(self):
        prepare_database(self.seed, self.database)
        live_file = self.live_dir / "transactions.jsonl"
        self.live_dir.mkdir(parents=True)
        live_file.write_text('{"txn_id": "LIVE-partial', encoding="utf-8")
        self.assertEqual(sync_live_events(self.database, live_file), 0)
        self.assertEqual(_count(self.database), 1000)

    def test_invalid_live_row_loads_nothing(self):
        prepare_database(self.seed, self.database)
        stream_live_transactions(self.live_dir, count=1, interval_seconds=0.0, seed=7)
        live_file = self.live_dir / "transactions.jsonl"
        row = json.loads(live_file.read_text(encoding="utf-8").splitlines()[0])
        row["amount"] = "-1.00"
        live_file.write_text(json.dumps(row) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            sync_live_events(self.database, live_file)
        self.assertEqual(_count(self.database), 1000)


if __name__ == "__main__":
    unittest.main()
