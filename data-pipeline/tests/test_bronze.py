import sys
from pathlib import Path

# Run from any folder: make the data-pipeline package importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from data_pipeline.bronze.manifest import (
    MANIFEST_NAME,
    verify_manifest,
    write_manifest,
)
from data_pipeline.silver.ingest import ingest_seed_sources

STARTER_RUN = Path(__file__).resolve().parents[2] / "seed_data" / "seed-small"
AS_OF = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


class BronzeManifestTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.run = Path(self._temporary.name) / "run"
        shutil.copytree(STARTER_RUN / "source", self.run / "source")
        write_manifest(self.run)

    def tearDown(self):
        self._temporary.cleanup()

    def test_untouched_sources_verify(self):
        self.assertEqual(verify_manifest(self.run), [])

    def test_changed_file_is_reported(self):
        (self.run / "source" / "disputes.csv").write_bytes(
            (self.run / "source" / "disputes.csv").read_bytes() + b"\n"
        )
        self.assertEqual(verify_manifest(self.run), ["changed: disputes.csv"])

    def test_added_and_missing_files_are_reported(self):
        (self.run / "source" / "extra.txt").write_text("new", encoding="utf-8")
        (self.run / "source" / "disputes.xml").unlink()
        self.assertEqual(
            verify_manifest(self.run),
            ["missing: disputes.xml", "added: extra.txt"],
        )

    def test_manifest_is_not_overwritten(self):
        with self.assertRaises(FileExistsError):
            write_manifest(self.run)
        self.assertTrue((self.run / MANIFEST_NAME).is_file())

    def test_ingest_refuses_changed_bronze_before_writing_silver(self):
        database = self.run / "copilot.sqlite3"
        ingest_seed_sources(self.run / "source", database, "small", 42, AS_OF)
        first_count = self._count(database, "transactions")
        self.assertEqual(first_count, 1000)

        (self.run / "source" / "transactions.csv").write_bytes(
            (self.run / "source" / "transactions.csv").read_bytes() + b"\n"
        )
        with self.assertRaises(ValueError) as context:
            ingest_seed_sources(self.run / "source", database, "small", 42, AS_OF)
        self.assertIn("changed: transactions.csv", str(context.exception))
        self.assertEqual(self._count(database, "transactions"), first_count)

    @staticmethod
    def _count(database: Path, table: str) -> int:
        connection = sqlite3.connect(database)
        try:
            return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            connection.close()


class StarterRunManifestTests(unittest.TestCase):
    def test_committed_starter_run_matches_its_manifest(self):
        self.assertEqual(verify_manifest(STARTER_RUN), [])


if __name__ == "__main__":
    unittest.main()
