"""Wiring extraction into the silver build (W2): extract mode, quarantine, and database reuse.

Builds use temporary databases from the baseline seed. The default "records" mode is unchanged and
is covered by the existing ingestion tests.
"""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))

from data_pipeline.build import prepare_database

SEED = ROOT / "seed_data" / "seed-small"
HAVE_SEED = SEED.is_dir()


def _expected_texts():
    rows = {}
    for line in (SEED / "source" / "document_records.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["document_id"]] = row["text"]
    return rows


@unittest.skipUnless(HAVE_SEED, "seed files are local-only and not provisioned")
class ExtractModeBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="w2_build_"))
        cls.expected = _expected_texts()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def _build(self, name, **kwargs):
        db = self.temp / f"{name}.sqlite3"
        result = prepare_database(seed_run=SEED, database_path=db, force=True, **kwargs)
        return db, result

    def test_extract_without_ocr_loads_pdfs_and_quarantines_images(self):
        db, result = self._build("no_ocr", document_mode="extract")
        self.assertEqual(result.document_counts, {"documents_loaded": 52, "documents_quarantined": 5})
        connection = sqlite3.connect(db)
        try:
            quarantined = connection.execute(
                "SELECT document_id, method, reason FROM document_quarantine ORDER BY document_id"
            ).fetchall()
            loaded = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            mode = connection.execute("SELECT value FROM metadata WHERE key='document_mode'").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(loaded, 52)
        self.assertEqual(len(quarantined), 5)
        self.assertTrue(all(row[1:] == ("none", "ocr_unavailable") for row in quarantined))
        self.assertTrue(all(row[0].startswith("EVID-") for row in quarantined))
        self.assertEqual(mode, "extract")

    def test_extract_with_a_reconciling_ocr_engine_loads_every_document(self):
        def engine(path):
            return self.expected[path.stem]

        db, result = self._build("with_ocr", document_mode="extract", ocr=engine)
        self.assertEqual(result.document_counts, {"documents_loaded": 57, "documents_quarantined": 0})

    def test_ocr_text_that_does_not_reconcile_is_quarantined(self):
        db, result = self._build("bad_ocr", document_mode="extract",
                                 ocr=lambda path: "Completely unrelated merchant statement about parcels.")
        self.assertEqual(result.document_counts["documents_quarantined"], 5)
        connection = sqlite3.connect(db)
        try:
            reasons = {r[0] for r in connection.execute("SELECT reason FROM document_quarantine")}
            stored = connection.execute("SELECT COUNT(*) FROM documents WHERE document_type='merchant_evidence'").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(reasons, {"reconciliation_mismatch"})
        self.assertEqual(stored, 47)

    def test_records_database_is_not_reused_for_extract_mode(self):
        self._build("reuse_records", document_mode="records")
        db = self.temp / "reuse_records.sqlite3"
        result = prepare_database(seed_run=SEED, database_path=db, document_mode="extract")
        self.assertEqual(result.action, "rebuilt")

    def test_extract_database_is_reused_for_extract_mode(self):
        db, _ = self._build("reuse_extract", document_mode="extract")
        result = prepare_database(seed_run=SEED, database_path=db, document_mode="extract")
        self.assertEqual(result.action, "reused")

    def test_unknown_document_mode_is_refused(self):
        db = self.temp / "bad_mode.sqlite3"
        with self.assertRaises(ValueError):
            prepare_database(seed_run=SEED, database_path=db, force=True, document_mode="magic")


if __name__ == "__main__":
    unittest.main()
