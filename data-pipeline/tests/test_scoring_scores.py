import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from data_pipeline.scoring.models import ScoreIn
from data_pipeline.scoring.score import insert_score, insert_scores
from data_pipeline.silver.database import ensure_scores_table, initialize_database

EXPECTED_COLUMNS = [
    "txn_id", "run_id", "rules_version", "model_version",
    "score", "alert", "reason_codes", "scored_at",
]


def _row(**overrides):
    base = {
        "txn_id": "TXN-0000001",
        "run_id": "run-test-1",
        "rules_version": "rules_v2",
        "model_version": "model_v2",
        "score": 0.82,
        "alert": 1,
        "reason_codes": ["IP_TXNS_PRIOR_24H_HIGH"],
        "scored_at": "2026-12-16T12:00:00Z",
    }
    base.update(overrides)
    return base


class ScoresTableTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.path = self.temp / "test.sqlite3"
        connection = initialize_database(self.path)
        connection.execute(
            "INSERT INTO transactions (txn_id, timestamp, amount, currency, payment_method, card_token, "
            "bin, last4, customer_id, merchant_id, device_id, ip, reason_codes, "
            "source_transaction_type, source_system, idempotency_key) VALUES "
            "('TXN-0000001', '2026-12-01T10:00:00Z', '100.00', 'INR', 'card', 'CARD-1', 'SYN001', "
            "'1234', 'CUST-1', 'M-1', 'DEV-1', 'IP-1', '[]', 'PURCHASE', 'test', 'TXN-0000001')"
        )
        connection.commit()
        connection.close()
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row

    def tearDown(self):
        self.connection.close()
        shutil.rmtree(self.temp)

    def _count(self):
        return self.connection.execute("SELECT COUNT(*) FROM scores").fetchone()[0]

    def test_table_has_the_planned_columns_and_key(self):
        columns = [r[1] for r in self.connection.execute("PRAGMA table_info(scores)")]
        self.assertEqual(columns, EXPECTED_COLUMNS)
        pk = [r[1] for r in self.connection.execute("PRAGMA table_info(scores)") if r[5]]
        self.assertEqual(pk, ["txn_id", "rules_version", "model_version"])

    def test_ensure_is_safe_to_call_twice(self):
        ensure_scores_table(self.connection)
        ensure_scores_table(self.connection)
        self.assertEqual(self._count(), 0)

    def test_valid_row_is_written_with_json_reason_codes(self):
        self.assertTrue(insert_score(self.connection, _row()))
        stored = self.connection.execute("SELECT * FROM scores").fetchone()
        self.assertEqual(stored["score"], 0.82)
        self.assertEqual(stored["alert"], 1)
        self.assertEqual(stored["reason_codes"], '["IP_TXNS_PRIOR_24H_HIGH"]')
        self.assertEqual(stored["scored_at"], "2026-12-16T12:00:00Z")

    def test_replaying_the_same_score_is_ignored(self):
        self.assertTrue(insert_score(self.connection, _row()))
        self.assertFalse(insert_score(self.connection, _row(score=0.10, alert=0)))
        self.assertEqual(self._count(), 1)
        stored = self.connection.execute("SELECT score, alert FROM scores").fetchone()
        self.assertEqual((stored["score"], stored["alert"]), (0.82, 1))

    def test_a_new_model_version_adds_rows_for_comparison(self):
        insert_score(self.connection, _row())
        insert_score(self.connection, _row(model_version="model_v3"))
        self.assertEqual(self._count(), 2)

    def test_invalid_scores_and_codes_are_refused_and_nothing_is_written(self):
        bad_rows = [
            _row(score=1.5),
            _row(score=-0.1),
            _row(alert=2),
            _row(reason_codes=[]),
            _row(reason_codes=["lower_case"]),
            _row(reason_codes=["A_CODE", "A_CODE"]),
            _row(rules_version="v2"),
            _row(scored_at="2026-12-16T12:00:00"),  # no offset
        ]
        for row in bad_rows:
            with self.assertRaises(ValidationError, msg=str(row)):
                insert_score(self.connection, row)
        self.assertEqual(self._count(), 0)

    def test_validation_errors_do_not_echo_the_input_value(self):
        with self.assertRaises(ValidationError) as caught:
            insert_score(self.connection, _row(score=7.25, txn_id="TXN-SECRET-123"))
        message = str(caught.exception)
        self.assertNotIn("TXN-SECRET-123", message)
        self.assertNotIn("7.25", message)

    def test_batch_with_one_bad_row_writes_nothing(self):
        rows = [_row(), _row(txn_id="TXN-0000002", score=2.0)]
        with self.assertRaises(ValidationError):
            insert_scores(self.connection, rows)
        self.assertEqual(self._count(), 0)

    def test_batch_writes_all_valid_rows(self):
        rows = [_row(), _row(model_version="model_v3")]
        self.assertEqual(insert_scores(self.connection, rows), 2)
        self.assertEqual(self._count(), 2)

    def test_score_for_an_unknown_transaction_is_refused_by_the_database(self):
        self.connection.execute("PRAGMA foreign_keys = ON")
        with self.assertRaises(sqlite3.IntegrityError):
            insert_score(self.connection, _row(txn_id="TXN-MISSING"))
        self.assertEqual(self._count(), 0)


class ScoreModelTests(unittest.TestCase):
    def test_storage_row_has_text_timestamp_and_json_codes(self):
        row = ScoreIn.model_validate(_row()).storage_row()
        self.assertEqual(row["reason_codes"], '["IP_TXNS_PRIOR_24H_HIGH"]')
        self.assertEqual(row["scored_at"], "2026-12-16T12:00:00Z")
        self.assertIsInstance(row["score"], float)
        self.assertIsInstance(row["alert"], int)


if __name__ == "__main__":
    unittest.main()
