import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT.parent))

from data_scripts_generator.live import LIVE_FILE_NAME, stream_live_transactions


class LiveStreamTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.live_dir = Path(self._temporary.name) / "live_data"

    def tearDown(self):
        self._temporary.cleanup()

    def _lines(self):
        return (self.live_dir / LIVE_FILE_NAME).read_text(encoding="utf-8").splitlines()

    def test_writes_unlabelled_live_events_as_json_lines(self):
        result = stream_live_transactions(
            self.live_dir, count=4, interval_seconds=0.0, seed=11
        )
        self.assertEqual(result.written, 4)
        rows = [json.loads(line) for line in self._lines()]
        for row in rows:
            self.assertTrue(row["txn_id"].startswith("LIVE-"))
            self.assertEqual(row["idempotency_key"], row["txn_id"])
            self.assertIsNone(row["gt_fraud"])
            self.assertIsNone(row["gt_ring_id"])
            self.assertEqual(row["reason_codes"], [])
        self.assertEqual(len({row["txn_id"] for row in rows}), 4)

    def test_appends_across_runs(self):
        stream_live_transactions(self.live_dir, count=2, interval_seconds=0.0, seed=1)
        stream_live_transactions(self.live_dir, count=3, interval_seconds=0.0, seed=2)
        self.assertEqual(len(self._lines()), 5)

    def test_writes_no_database(self):
        stream_live_transactions(self.live_dir, count=2, interval_seconds=0.0, seed=3)
        self.assertEqual(sorted(p.name for p in self.live_dir.iterdir()), [LIVE_FILE_NAME])

    def test_generator_does_not_depend_on_the_pipeline(self):
        for path in PROJECT.rglob("*.py"):
            if "archive" in path.parts or "tests" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from data_pipeline", source, str(path))
            self.assertNotIn("import data_pipeline", source, str(path))


if __name__ == "__main__":
    unittest.main()
