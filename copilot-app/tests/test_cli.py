import sys
from pathlib import Path

# Run from any folder: make this project and data-pipeline importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "data-pipeline"))

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

from copilot_app.cli import DEFAULT_DB, main
from data_pipeline.gold.dispute_queue import build_queue, open_readonly
from data_pipeline.silver.database import initialize_database
from data_pipeline.silver.writer import insert_dispute, insert_transaction, set_metadata

AS_OF = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _transaction(txn_id: str) -> dict:
    return {
        "txn_id": txn_id,
        "timestamp": "2026-12-01T10:00:00Z",
        "amount": "42.50",
        "currency": "INR",
        "payment_method": "card",
        "card_token": "CARDTOK-0001",
        "bin": "411111",
        "last4": "1111",
        "customer_id": "CUST-0001",
        "merchant_id": "MERCH-0001",
        "device_id": "DEV-0001",
        "ip": "203.0.113.1",
        "source_transaction_type": "card_purchase",
    }


def _dispute(dispute_id: str, txn_id: str, due_at: str) -> dict:
    return {
        "dispute_id": dispute_id,
        "txn_id": txn_id,
        "reason_code": "fraudulent_transaction",
        "received_at": "2026-12-10T08:00:00Z",
        "due_at": due_at,
        "evidence_refs": ["EVID-1"],
        "status": "open",
        "outcome": None,
        "source_system": "test_fixture",
    }


class QueueCliTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temporary.name) / "copilot.sqlite3"
        connection = initialize_database(self.db_path)
        for txn_id in ("TXN-A", "TXN-B", "TXN-C"):
            insert_transaction(connection, _transaction(txn_id))
        # Overdue, inside the 48h window, and outside it.
        insert_dispute(connection, _dispute("DISP-A", "TXN-A", "2026-12-14T08:00:00Z"))
        insert_dispute(connection, _dispute("DISP-B", "TXN-B", "2026-12-15T12:00:00Z"))
        insert_dispute(connection, _dispute("DISP-C", "TXN-C", "2026-12-19T12:00:00Z"))
        set_metadata(connection, "as_of", "2026-12-14T12:00:00Z")
        connection.commit()
        connection.close()

    def tearDown(self):
        self._temporary.cleanup()

    def test_cli_json_matches_function_output(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(
                [
                    "queue",
                    "--db",
                    str(self.db_path),
                    "--as-of",
                    "2026-12-14T12:00:00Z",
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["window_hours"], 48.0)

        connection = open_readonly(self.db_path)
        try:
            expected = build_queue(connection, as_of=AS_OF)
        finally:
            connection.close()
        self.assertEqual(payload["disputes"], expected)

    def test_cli_text_output_and_missing_database(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["queue", "--db", str(self.db_path), "--as-of", "2026-12-14T12:00:00Z"]), 0)
        text = stdout.getvalue()
        self.assertIn("DISP-A", text)
        self.assertIn("OVERDUE", text)
        self.assertIn("DUE<=WIN", text)

        missing = Path(self._temporary.name) / "missing.sqlite3"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["queue", "--db", str(missing)]), 2)

    def test_default_database_is_the_starter_seed(self):
        self.assertEqual(DEFAULT_DB.parent.name, "database")
        self.assertEqual(DEFAULT_DB.name, "copilot.sqlite3")


if __name__ == "__main__":
    unittest.main()
