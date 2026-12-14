import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

# Run from any folder: data-pipeline and the repo root (for the generator).
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from data_pipeline.build import (
    CURSOR_KEY,
    EPOCH_KEY,
    FINGERPRINT_KEY,
    prepare_database,
    seed_fingerprint,
    sync_live_events,
)
from data_pipeline.silver.database import initialize_database
from data_scripts_generator.live import LiveFeed
from data_scripts_generator.server import make_server

PERMANENT_SEED = ROOT / "seed_data" / "seed-small"


def _count(database: Path, table: str = "transactions") -> int:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        connection.close()


def _metadata(database: Path, key: str):
    connection = sqlite3.connect(database)
    try:
        row = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None
    finally:
        connection.close()


def _set_metadata(database: Path, key: str, value: str) -> None:
    connection = sqlite3.connect(database)
    try:
        connection.execute("UPDATE metadata SET value = ? WHERE key = ?", (value, key))
        connection.commit()
    finally:
        connection.close()


class _Workspace(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        base = Path(self._temporary.name)
        self.seed = base / "seed"
        shutil.copytree(PERMANENT_SEED, self.seed)
        self.database = base / "database" / "copilot.sqlite3"

    def tearDown(self):
        self._temporary.cleanup()

    def _serve(self, feed):
        """Run a generator server for feed on a free local port; return its base URL."""
        server = make_server(feed, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"


class PrepareTests(_Workspace):
    def test_builds_once_then_reuses(self):
        self.assertEqual(prepare_database(self.seed, self.database).action, "built")
        self.assertEqual(_count(self.database), 1000)
        self.assertEqual(prepare_database(self.seed, self.database).action, "reused")
        self.assertFalse(self.database.with_name("copilot.sqlite3.tmp").exists())

    def test_stored_fingerprint_matches_the_seed(self):
        prepare_database(self.seed, self.database)
        self.assertEqual(_metadata(self.database, FINGERPRINT_KEY), seed_fingerprint(self.seed))

    def test_rebuilds_when_database_belongs_to_another_seed(self):
        prepare_database(self.seed, self.database)
        _set_metadata(self.database, FINGERPRINT_KEY, "another-seed")
        self.assertEqual(prepare_database(self.seed, self.database).action, "rebuilt")
        self.assertEqual(prepare_database(self.seed, self.database).action, "reused")

    def test_rebuilds_a_database_with_no_fingerprint(self):
        self.database.parent.mkdir(parents=True)
        initialize_database(self.database).close()
        self.assertEqual(prepare_database(self.seed, self.database).action, "rebuilt")
        self.assertEqual(_count(self.database), 1000)

    def test_force_rebuilds_even_when_matching(self):
        prepare_database(self.seed, self.database)
        self.assertEqual(prepare_database(self.seed, self.database, force=True).action, "rebuilt")

    def test_changed_seed_is_refused_and_database_is_left_alone(self):
        prepare_database(self.seed, self.database)
        disputes = self.seed / "source" / "disputes.csv"
        disputes.write_bytes(disputes.read_bytes() + b"\n")
        with self.assertRaises(ValueError) as context:
            prepare_database(self.seed, self.database)
        self.assertIn("changed: disputes.csv", str(context.exception))
        self.assertEqual(_count(self.database), 1000)


class LiveSyncTests(_Workspace):
    def setUp(self):
        super().setUp()
        prepare_database(self.seed, self.database)

    def test_pulls_each_event_once(self):
        feed = LiveFeed(seed=3)
        for _ in range(3):
            feed.emit()
        base = self._serve(feed)
        self.assertEqual(sync_live_events(self.database, base), 3)
        self.assertEqual(sync_live_events(self.database, base), 0)
        for _ in range(2):
            feed.emit()
        self.assertEqual(sync_live_events(self.database, base), 2)
        self.assertEqual(_count(self.database), 1005)

    def test_stores_the_epoch_and_cursor(self):
        feed = LiveFeed(seed=3)
        feed.emit()
        base = self._serve(feed)
        sync_live_events(self.database, base)
        self.assertEqual(_metadata(self.database, EPOCH_KEY), feed.epoch)
        self.assertEqual(_metadata(self.database, CURSOR_KEY), "1")

    def test_generator_restart_is_detected_and_events_reload(self):
        first = LiveFeed(seed=3)
        first.emit()
        first.emit()
        sync_live_events(self.database, self._serve(first))
        self.assertEqual(_count(self.database), 1002)

        second = LiveFeed(seed=4)  # new epoch, offsets start again at 0
        for _ in range(3):
            second.emit()
        loaded = sync_live_events(self.database, self._serve(second))
        self.assertEqual(loaded, 3)
        self.assertEqual(_count(self.database), 1005)
        self.assertEqual(_metadata(self.database, EPOCH_KEY), second.epoch)

    def test_unreachable_generator_raises_and_changes_nothing(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]  # closed again: nothing listens here
        with self.assertRaises(OSError):
            sync_live_events(self.database, f"http://127.0.0.1:{port}")
        self.assertEqual(_count(self.database), 1000)
        self.assertIsNone(_metadata(self.database, CURSOR_KEY))

    def test_invalid_event_loads_nothing_and_keeps_the_cursor(self):
        feed = LiveFeed(seed=3)
        feed.emit()
        feed._events[0]["amount"] = "-1.00"
        with self.assertRaises(ValueError):
            sync_live_events(self.database, self._serve(feed))
        self.assertEqual(_count(self.database), 1000)
        self.assertIsNone(_metadata(self.database, CURSOR_KEY))


if __name__ == "__main__":
    unittest.main()
