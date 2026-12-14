import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from copilot_app.models import QueueItem, QueueRequest, QueueSourceRow
from data.generator_app.ingest import _read_disputes, _read_transactions
from data.generator_app.models import DisputeIn, TransactionIn
from data.generator_app.storage import (
    initialize_database,
    insert_dispute,
    insert_transaction,
)

SEED_SOURCE = (
    Path(__file__).resolve().parents[1] / "data" / "generated" / "seed-small" / "source"
)
PAN = "4111 1111 1111 1111"


def valid_transaction(**overrides):
    row = {
        "txn_id": "TXN-0000001",
        "timestamp": "2026-12-09T02:17:24Z",
        "amount": "1274.91",
        "currency": "INR",
        "payment_method": "wallet",
        "card_token": "CARD-TOKEN-0000251",
        "bin": "SYN001",
        "last4": "3657",
        "customer_id": "CUST-0000036",
        "merchant_id": "M-20094",
        "device_id": "DEVICE-TOKEN-0000001",
        "ip": "IP-SUBNET-TOKEN-00001",
        "fraud_score": "",
        "reason_codes": "[]",
        "gt_fraud": 1,
        "gt_ring_id": "RING-001",
        "source_transaction_type": "PURCHASE",
        "source_system": "synthetic_payment_simulator",
        "idempotency_key": "TXN-0000001",
    }
    row.update(overrides)
    return row


def valid_dispute(**overrides):
    row = {
        "dispute_id": "DISP-0000001",
        "txn_id": "TXN-0000131",
        "reason_code": "service_not_provided",
        "received_at": "2026-12-08T08:00:00Z",
        "due_at": "2026-12-14T08:00:00Z",
        "evidence_refs": '["EVID-000001", "EVID-000002"]',
        "status": "open",
        "outcome": "",
        "source_system": "synthetic_dispute_simulator",
    }
    row.update(overrides)
    return row


class TransactionModelTests(unittest.TestCase):
    def test_accepts_csv_shape_and_defaults_idempotency_key(self):
        model = TransactionIn.model_validate(valid_transaction(idempotency_key=None))
        self.assertEqual(model.idempotency_key, "TXN-0000001")
        self.assertIsNone(model.fraud_score)
        self.assertEqual(model.reason_codes, [])

    def test_accepts_live_stream_shape(self):
        live = valid_transaction(
            txn_id="LIVE-20261214T120000-abc",
            gt_fraud=None,
            gt_ring_id=None,
            reason_codes=[],
            fraud_score=None,
        )
        self.assertEqual(TransactionIn.model_validate(live).gt_fraud, None)

    def test_rejects_non_positive_amount(self):
        for amount in ("0", "-5.00"):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                TransactionIn.model_validate(valid_transaction(amount=amount))

    def test_rejects_naive_timestamp(self):
        with self.assertRaises(ValidationError):
            TransactionIn.model_validate(valid_transaction(timestamp="2026-12-09T02:17:24"))

    def test_rejects_unknown_payment_method_and_currency(self):
        with self.assertRaises(ValidationError):
            TransactionIn.model_validate(valid_transaction(payment_method="cheque"))
        with self.assertRaises(ValidationError):
            TransactionIn.model_validate(valid_transaction(currency="inr"))

    def test_rejects_bad_last4_and_missing_required_field(self):
        with self.assertRaises(ValidationError):
            TransactionIn.model_validate(valid_transaction(last4="12a4"))
        row = valid_transaction()
        del row["ip"]
        with self.assertRaises(ValidationError):
            TransactionIn.model_validate(row)

    def test_rejects_pan_shaped_card_token_without_echoing_it(self):
        with self.assertRaises(ValidationError) as context:
            TransactionIn.model_validate(valid_transaction(card_token=PAN))
        message = str(context.exception)
        self.assertIn("PAN-shaped", message)
        self.assertNotIn("4111", message)
        self.assertNotIn(PAN, message)

    def test_rejects_malformed_reason_codes(self):
        with self.assertRaises(ValueError):
            TransactionIn.model_validate(valid_transaction(reason_codes="not-json"))


class DisputeModelTests(unittest.TestCase):
    def test_accepts_seed_shape_and_parses_evidence_refs(self):
        model = DisputeIn.model_validate(valid_dispute())
        self.assertEqual(model.evidence_refs, ["EVID-000001", "EVID-000002"])
        self.assertIsNone(model.outcome)

    def test_accepts_responded_with_outcome(self):
        model = DisputeIn.model_validate(
            valid_dispute(status="responded", outcome="won")
        )
        self.assertEqual(model.outcome, "won")

    def test_rejects_due_before_received(self):
        with self.assertRaises(ValidationError):
            DisputeIn.model_validate(
                valid_dispute(
                    received_at="2026-12-15T08:00:00Z",
                    due_at="2026-12-14T08:00:00Z",
                )
            )

    def test_rejects_unknown_status_outcome_and_evidence_shape(self):
        with self.assertRaises(ValidationError):
            DisputeIn.model_validate(valid_dispute(status="closed"))
        with self.assertRaises(ValidationError):
            DisputeIn.model_validate(valid_dispute(status="responded", outcome="maybe"))
        with self.assertRaises(ValidationError):
            DisputeIn.model_validate(valid_dispute(evidence_refs='{"a": 1}'))


class QueueModelTests(unittest.TestCase):
    def test_request_rejects_negative_window_zero_limit_and_naive_as_of(self):
        with self.assertRaises(ValidationError):
            QueueRequest(window_hours=-1)
        with self.assertRaises(ValidationError):
            QueueRequest(limit=0)
        with self.assertRaises(ValidationError):
            QueueRequest(as_of=datetime(2026, 12, 14, 12))

    def test_source_row_rejects_non_open_status(self):
        with self.assertRaises(ValidationError):
            QueueSourceRow.model_validate(
                {
                    "dispute_id": "DISP-1",
                    "txn_id": "TXN-1",
                    "reason_code": "x",
                    "status": "responded",
                    "received_at": "2026-12-08T08:00:00Z",
                    "due_at": "2026-12-14T08:00:00Z",
                    "evidence_refs": "[]",
                }
            )

    def test_output_rejects_extra_fields_and_overdue_without_priority(self):
        base = {
            "dispute_id": "DISP-1",
            "txn_id": "TXN-1",
            "reason_code": "x",
            "status": "open",
            "received_at": "2026-12-08T08:00:00Z",
            "due_at": "2026-12-14T08:00:00Z",
            "hours_until_due": 5.0,
            "evidence_count": 0,
            "overdue": False,
            "demo_priority": False,
        }
        QueueItem(**base)  # valid baseline
        with self.assertRaises(ValidationError):
            QueueItem(**base, card_token="CARD-TOKEN-0000251")
        with self.assertRaises(ValidationError):
            QueueItem(**{**base, "overdue": True, "demo_priority": False})


class FailClosedStorageTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.connection = initialize_database(
            Path(self._temporary.name) / "copilot.sqlite3"
        )

    def tearDown(self):
        self.connection.close()
        self._temporary.cleanup()

    def test_invalid_transaction_writes_nothing(self):
        with self.assertRaises(ValidationError) as context:
            insert_transaction(self.connection, valid_transaction(card_token=PAN))
        self.assertNotIn("4111", str(context.exception))
        count = self.connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        self.assertEqual(count, 0)

    def test_invalid_dispute_writes_nothing(self):
        insert_transaction(self.connection, valid_transaction())
        with self.assertRaises(ValidationError):
            insert_dispute(
                self.connection,
                valid_dispute(due_at="2026-12-01T08:00:00Z"),
            )
        count = self.connection.execute("SELECT COUNT(*) FROM disputes").fetchone()[0]
        self.assertEqual(count, 0)

    def test_valid_rows_store_normalized_values(self):
        insert_transaction(self.connection, valid_transaction(timestamp="2026-12-09T02:17:24+00:00"))
        insert_dispute(self.connection, valid_dispute(txn_id="TXN-0000001", outcome=""))
        txn = self.connection.execute(
            "SELECT timestamp, amount, idempotency_key FROM transactions"
        ).fetchone()
        dispute = self.connection.execute(
            "SELECT due_at, outcome, evidence_refs FROM disputes"
        ).fetchone()
        self.assertEqual(tuple(txn), ("2026-12-09T02:17:24Z", "1274.91", "TXN-0000001"))
        self.assertEqual(dispute["due_at"], "2026-12-14T08:00:00Z")
        self.assertIsNone(dispute["outcome"])
        self.assertEqual(dispute["evidence_refs"], '["EVID-000001", "EVID-000002"]')


@unittest.skipUnless(SEED_SOURCE.is_dir(), "starter seed sources are not present")
class SeedSourceValidationTests(unittest.TestCase):
    def test_every_starter_transaction_and_dispute_validates(self):
        transactions = _read_transactions(SEED_SOURCE)
        disputes = _read_disputes(SEED_SOURCE)
        self.assertEqual(len(transactions), 1000)
        self.assertEqual(len(disputes), 50)
        for row in transactions:
            TransactionIn.model_validate(row)
        for row in disputes:
            DisputeIn.model_validate(row)


if __name__ == "__main__":
    unittest.main()
