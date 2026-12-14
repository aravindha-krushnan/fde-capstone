import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT.parent))

from data_scripts_generator.live import LiveFeed, run_emitter
from data_scripts_generator.server import make_server


class LiveFeedTests(unittest.TestCase):
    def test_emits_unlabelled_unique_events(self):
        feed = LiveFeed(seed=11)
        for _ in range(4):
            feed.emit()
        events = feed.read_after(0)["events"]
        self.assertEqual(len(events), 4)
        self.assertEqual(len({event["txn_id"] for event in events}), 4)
        for event in events:
            self.assertTrue(event["txn_id"].startswith("LIVE-"))
            self.assertEqual(event["idempotency_key"], event["txn_id"])
            self.assertIsNone(event["gt_fraud"])
            self.assertIsNone(event["gt_ring_id"])
            self.assertEqual(event["reason_codes"], [])

    def test_read_after_returns_only_newer_events(self):
        feed = LiveFeed(seed=5)
        for _ in range(5):
            feed.emit()
        page = feed.read_after(3)
        self.assertEqual(page["next"], 5)
        self.assertEqual(len(page["events"]), 2)
        self.assertEqual(feed.read_after(5)["events"], [])

    def test_each_process_has_its_own_epoch(self):
        self.assertNotEqual(LiveFeed(seed=1).epoch, LiveFeed(seed=1).epoch)

    def test_emitter_stops_at_count(self):
        feed = LiveFeed(seed=2)
        emitted = run_emitter(
            feed, interval_seconds=0.0, count=3, stop=threading.Event()
        )
        self.assertEqual(emitted, 3)
        self.assertEqual(feed.read_after(0)["next"], 3)


class LiveServerTests(unittest.TestCase):
    def setUp(self):
        self.feed = LiveFeed(seed=9)
        for _ in range(3):
            self.feed.emit()
        self.server = make_server(self.feed, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_serves_events_after_an_offset(self):
        status, payload = self._get("/live/events?after=1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["epoch"], self.feed.epoch)
        self.assertEqual(payload["next"], 3)
        self.assertEqual(len(payload["events"]), 2)

    def test_rejects_bad_offsets_and_unknown_paths(self):
        self.assertEqual(self._get("/live/events?after=-1")[0], 400)
        self.assertEqual(self._get("/live/events?after=abc")[0], 400)
        self.assertEqual(self._get("/other")[0], 404)

    def test_generator_does_not_depend_on_the_pipeline(self):
        for path in PROJECT.rglob("*.py"):
            if "archive" in path.parts or "tests" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from data_pipeline", source, str(path))
            self.assertNotIn("import data_pipeline", source, str(path))


if __name__ == "__main__":
    unittest.main()
