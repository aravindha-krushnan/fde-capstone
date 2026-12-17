"""Every ingested source reconciles with its files (brief: ingestion of each source type).

Counts are taken from the seed's own files and compared with the database. Skipped if the seed or
database is not present locally.
"""

import csv
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH

SEED = Path(__file__).resolve().parents[2] / "seed_data" / "seed-small" / "source"


@unittest.skipUnless(SEED.exists() and DATABASE_PATH.exists(), "seed or database not present locally")
class Reconciliation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = sqlite3.connect(f"file:{DATABASE_PATH.as_posix()}?mode=ro", uri=True)
        # Seed rows only: the live database also holds LIVE- transactions from a later sync.
        cls.counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("disputes", "complaints", "device_events", "documents")}
        cls.counts["transactions"] = c.execute(
            "SELECT COUNT(*) FROM transactions WHERE txn_id NOT LIKE 'LIVE-%'").fetchone()[0]
        c.close()

    def _lines(self, name):
        return sum(1 for line in (SEED / name).read_text(encoding="utf-8").splitlines() if line.strip())

    def test_transactions_from_csv_and_json_lines(self):
        with (SEED / "transactions.csv").open(encoding="utf-8", newline="") as f:
            csv_rows = sum(1 for _ in csv.DictReader(f))
        self.assertEqual(self.counts["transactions"], csv_rows + self._lines("transactions.jsonl"))

    def test_disputes_from_csv_and_xml(self):
        import xml.etree.ElementTree as ET
        with (SEED / "disputes.csv").open(encoding="utf-8", newline="") as f:
            csv_rows = sum(1 for _ in csv.DictReader(f))
        xml_rows = len(ET.parse(SEED / "disputes.xml").getroot().findall("dispute"))
        self.assertEqual(self.counts["disputes"], csv_rows + xml_rows)

    def test_complaints_from_eml_and_txt_files(self):
        files = [p for p in (SEED / "complaints").iterdir() if p.suffix.lower() in {".eml", ".txt"}]
        self.assertEqual(self.counts["complaints"], len(files))

    def test_device_events_from_json_lines(self):
        self.assertEqual(self.counts["device_events"], self._lines("device_events.jsonl"))

    def test_documents_are_evidence_files_plus_policies(self):
        evidence = [p for p in (SEED / "evidence").iterdir() if p.is_file()]
        policies = [p for p in (SEED / "policies").iterdir() if p.is_file()]
        self.assertEqual(self.counts["documents"], len(evidence) + len(policies))


if __name__ == "__main__":
    unittest.main()
