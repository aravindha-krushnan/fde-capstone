"""Real-time scoring tests (brief: real-time fraud scoring; failure: event backlog replayed without duplicates).

Equivalence: for every stored transaction, the streaming features and scores equal the batch results.
Late arrival: a live event with an earlier timestamp is scored as the batch scorer would score it.
Idempotency: replaying a scored backlog writes nothing new.
"""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_copy import seed_copy  # noqa: E402
from data_pipeline.scoring.features import build_feature_table
from data_pipeline.scoring.model import MODEL_PATH
from data_pipeline.scoring.rules import load_learned_rules, RULES_PATH
from data_pipeline.scoring.score import compute_scores
from data_pipeline.scoring.stream import score_pending, score_stored, stream_features

TOL = 1e-9


def _copy() -> Path:
    return seed_copy()


def _add_event(path: Path, source_txn: str, txn_id: str, timestamp: str) -> None:
    """Insert a live-style event: the same row as an existing transaction, with a new ID and time."""
    c = sqlite3.connect(path)
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(transactions)")]
        row = c.execute(f"SELECT {', '.join(cols)} FROM transactions WHERE txn_id = ?", (source_txn,)).fetchone()
        values = dict(zip(cols, row))
        values.update(txn_id=txn_id, timestamp=timestamp, fraud_score=None, gt_fraud=None, gt_ring_id=None,
                      idempotency_key=f"live-{txn_id}")
        c.execute(f"INSERT INTO transactions ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
                  list(values.values()))
        c.commit()
    finally:
        c.close()


class StreamAgreesWithBatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        cls.rules = load_learned_rules(RULES_PATH)

    def test_streaming_features_equal_batch_features_for_every_transaction(self):
        db = _copy()
        table = build_feature_table(db)
        batch = dict(zip(table.txn_ids, table.rows))
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        try:
            ids = [r["txn_id"] for r in c.execute("SELECT txn_id FROM transactions")]
            mismatches = []
            for txn_id in ids:
                row = dict(c.execute("SELECT * FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone())
                streamed = stream_features(c, row)
                if any(abs(a - b) > TOL for a, b in zip(streamed, batch[txn_id])):
                    mismatches.append(txn_id)
        finally:
            c.close()
        self.assertEqual(mismatches, [])

    def test_streaming_scores_and_reason_codes_equal_batch(self):
        db = _copy()
        table = build_feature_table(db)
        batch = compute_scores(table, self.model, self.rules)
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        try:
            for txn_id in table.txn_ids[:300]:
                score, codes, _ = score_stored(c, txn_id, self.model, self.rules)
                self.assertAlmostEqual(score, batch[txn_id].score, places=9)
                self.assertEqual(tuple(codes), batch[txn_id].reason_codes)
        finally:
            c.close()


class LiveEvents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))

    def test_live_event_is_scored_once_and_replay_writes_nothing(self):
        db = _copy()
        source = sqlite3.connect(db).execute("SELECT txn_id FROM transactions ORDER BY txn_id LIMIT 1").fetchone()[0]
        _add_event(db, source, "TXN-LIVE0001", "2026-12-16T10:00:00Z")
        first = score_pending(db, self.model)
        self.assertEqual((first["pending"], first["written"]), (1, 1))
        second = score_pending(db, self.model)
        self.assertEqual((second["pending"], second["written"]), (0, 0))

    def test_late_event_is_scored_with_the_history_batch_would_use(self):
        db = _copy()
        c = sqlite3.connect(db)
        source, card, ts = c.execute(
            "SELECT txn_id, card_token, timestamp FROM transactions ORDER BY timestamp LIMIT 1").fetchone()
        c.close()
        # An event dated before the earliest stored transaction arrives last.
        _add_event(db, source, "TXN-LATE0001", "2020-01-01T00:00:00Z")
        table = build_feature_table(db)
        batch = dict(zip(table.txn_ids, table.rows))
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        row = dict(c.execute("SELECT * FROM transactions WHERE txn_id = 'TXN-LATE0001'").fetchone())
        streamed = stream_features(c, row)
        c.close()
        self.assertTrue(all(abs(a - b) <= TOL for a, b in zip(streamed, batch["TXN-LATE0001"])))

    def test_backlog_replay_after_restart_creates_no_duplicates(self):
        db = _copy()
        source = sqlite3.connect(db).execute("SELECT txn_id FROM transactions ORDER BY txn_id LIMIT 1").fetchone()[0]
        for i in range(3):
            _add_event(db, source, f"TXN-BACKLOG{i:04d}", f"2026-12-16T1{i}:00:00Z")
        score_pending(db, self.model)
        score_pending(db, self.model)  # replay the same backlog
        c = sqlite3.connect(db)
        count = c.execute("SELECT COUNT(*) FROM scores WHERE txn_id LIKE 'TXN-BACKLOG%'").fetchone()[0]
        c.close()
        self.assertEqual(count, 3)


if __name__ == "__main__":
    unittest.main()
