import sys
from pathlib import Path

# Run from any folder: make the data-pipeline package importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from data_pipeline.gold.dispute_queue import (
    QUEUE_COLUMNS,
    build_queue,
    default_as_of,
    format_table,
    open_readonly,
)
from data_pipeline.silver.database import initialize_database
from data_pipeline.silver.writer import insert_dispute, insert_transaction, set_metadata

AS_OF = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
STARTER_DB = Path(__file__).resolve().parents[2] / "database" / "copilot.sqlite3"

# Canary values that exist only in transactions. The queue must never return them.
CANARY_TOKEN = "CARDTOK-CANARY-7731"
CANARY_IP = "203.0.113.77"
CANARY_CUSTOMER = "CUST-CANARY-9911"


def _transaction(txn_id: str) -> dict:
    return {
        "txn_id": txn_id,
        "timestamp": "2026-12-01T10:00:00Z",
        "amount": "42.50",
        "currency": "INR",
        "payment_method": "card",
        "card_token": CANARY_TOKEN,
        "bin": "411111",
        "last4": "1111",
        "customer_id": CANARY_CUSTOMER,
        "merchant_id": "MERCH-0001",
        "device_id": "DEV-0001",
        "ip": CANARY_IP,
        "source_transaction_type": "card_purchase",
    }


def _dispute(dispute_id: str, txn_id: str, due_at: str, status: str = "open", evidence=None) -> dict:
    return {
        "dispute_id": dispute_id,
        "txn_id": txn_id,
        "reason_code": "fraudulent_transaction",
        "received_at": "2026-12-10T08:00:00Z",
        "due_at": due_at,
        "evidence_refs": evidence if evidence is not None else ["EVID-1"],
        "status": status,
        "outcome": None,
        "source_system": "test_fixture",
    }


class DisputeQueueTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temporary.name) / "copilot.sqlite3"
        connection = initialize_database(self.db_path)
        disputes = [
            # Overdue relative to AS_OF (due 4 hours earlier).
            _dispute("DISP-A", "TXN-A", "2026-12-14T08:00:00Z", evidence=["E1", "E2"]),
            # Due exactly now: priority, not overdue.
            _dispute("DISP-B", "TXN-B", "2026-12-14T12:00:00Z"),
            # Due exactly at the 48h boundary: priority.
            _dispute("DISP-C", "TXN-C", "2026-12-16T12:00:00Z"),
            # Just outside the 48h boundary: not priority.
            _dispute("DISP-D", "TXN-D", "2026-12-16T12:01:00Z"),
            # Same due time as DISP-E: tie-break by dispute_id.
            _dispute("DISP-F", "TXN-F", "2026-12-20T00:00:00Z"),
            _dispute("DISP-E", "TXN-E", "2026-12-20T00:00:00Z"),
            # Not open: must be excluded.
            _dispute("DISP-R", "TXN-R", "2026-12-13T00:00:00Z", status="responded"),
        ]
        for txn_id in ("TXN-A", "TXN-B", "TXN-C", "TXN-D", "TXN-E", "TXN-F", "TXN-R"):
            insert_transaction(connection, _transaction(txn_id))
        for dispute in disputes:
            insert_dispute(connection, dispute)
        set_metadata(connection, "as_of", "2026-12-14T12:00:00Z")
        connection.commit()
        connection.close()

    def tearDown(self):
        self._temporary.cleanup()

    def _queue(self, **kwargs):
        connection = open_readonly(self.db_path)
        try:
            return build_queue(connection, **kwargs)
        finally:
            connection.close()

    def test_only_open_disputes_are_returned_in_due_date_then_id_order(self):
        rows = self._queue(as_of=AS_OF)
        self.assertEqual(
            [row["dispute_id"] for row in rows],
            ["DISP-A", "DISP-B", "DISP-C", "DISP-D", "DISP-E", "DISP-F"],
        )

    def test_demo_window_boundary_and_overdue_flags(self):
        rows = {row["dispute_id"]: row for row in self._queue(as_of=AS_OF)}

        self.assertTrue(rows["DISP-A"]["overdue"])
        self.assertTrue(rows["DISP-A"]["demo_priority"])
        self.assertEqual(rows["DISP-A"]["hours_until_due"], -4.0)
        self.assertEqual(rows["DISP-A"]["evidence_count"], 2)

        self.assertFalse(rows["DISP-B"]["overdue"])
        self.assertTrue(rows["DISP-B"]["demo_priority"])

        self.assertTrue(rows["DISP-C"]["demo_priority"])
        self.assertEqual(rows["DISP-C"]["hours_until_due"], 48.0)

        self.assertFalse(rows["DISP-D"]["demo_priority"])
        self.assertFalse(rows["DISP-E"]["demo_priority"])

    def test_configurable_window_changes_priority_flags(self):
        narrow = {row["dispute_id"]: row["demo_priority"] for row in self._queue(as_of=AS_OF, window_hours=24)}
        self.assertTrue(narrow["DISP-B"])
        self.assertFalse(narrow["DISP-C"])

        zero = {row["dispute_id"]: row["demo_priority"] for row in self._queue(as_of=AS_OF, window_hours=0)}
        self.assertTrue(zero["DISP-A"])  # overdue is always inside the window
        self.assertTrue(zero["DISP-B"])
        self.assertFalse(zero["DISP-C"])

    def test_limit_and_invalid_arguments(self):
        self.assertEqual(len(self._queue(as_of=AS_OF, limit=2)), 2)
        connection = open_readonly(self.db_path)
        try:
            with self.assertRaises(ValueError):
                build_queue(connection, as_of=AS_OF, window_hours=-1)
            with self.assertRaises(ValueError):
                build_queue(connection, as_of=AS_OF, limit=0)
            with self.assertRaises(ValueError):
                build_queue(connection, as_of=datetime(2026, 12, 14, 12))  # naive
        finally:
            connection.close()

    def test_default_as_of_comes_from_metadata(self):
        connection = open_readonly(self.db_path)
        try:
            self.assertEqual(default_as_of(connection), AS_OF)
            rows = build_queue(connection)
        finally:
            connection.close()
        self.assertEqual(rows[0]["hours_until_due"], -4.0)

    def test_connection_is_read_only(self):
        connection = open_readonly(self.db_path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("UPDATE disputes SET status = 'responded'")
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM disputes")
        finally:
            connection.close()

        check = sqlite3.connect(self.db_path)
        try:
            open_count = check.execute(
                "SELECT COUNT(*) FROM disputes WHERE status = 'open'"
            ).fetchone()[0]
        finally:
            check.close()
        self.assertEqual(open_count, 6)

    def test_output_is_allowlisted_and_contains_no_transaction_canaries(self):
        rows = self._queue(as_of=AS_OF)
        allowed = set(QUEUE_COLUMNS) - {"evidence_refs"} | {
            "hours_until_due",
            "evidence_count",
            "overdue",
            "demo_priority",
            "priority_tier",
            "priority_reason",
        }
        for row in rows:
            self.assertLessEqual(set(row), allowed)

        serialized = json.dumps(rows) + format_table(rows)
        for canary in (CANARY_TOKEN, CANARY_IP, CANARY_CUSTOMER, "411111", "MERCH-0001", "DEV-0001"):
            self.assertNotIn(canary, serialized)


@unittest.skipUnless(STARTER_DB.exists(), "starter seed database is not present")
class StarterSeedQueueTests(unittest.TestCase):
    def test_starter_seed_has_40_open_disputes_sorted_by_due_date(self):
        connection = open_readonly(STARTER_DB)
        try:
            rows = build_queue(connection)
            self.assertEqual(default_as_of(connection), AS_OF)
        finally:
            connection.close()

        self.assertEqual(len(rows), 40)
        tiers = [row["priority_tier"] for row in rows]
        self.assertEqual(tiers, sorted(tiers), "queue must be grouped by priority tier")
        for tier in set(tiers):
            due_values = [row["due_at"] for row in rows if row["priority_tier"] == tier]
            self.assertEqual(due_values, sorted(due_values), f"tier {tier} must be in due-date order")
        self.assertTrue(all(row["status"] == "open" for row in rows))
        self.assertTrue(any(row["demo_priority"] for row in rows))
        self.assertTrue(all("card_token" not in row and "ip" not in row for row in rows))


class PriorityRuleTests(unittest.TestCase):
    """PRIORITY_RULE: overdue, then in-window without evidence, then in-window with evidence, then later."""

    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temporary.name) / "copilot.sqlite3"
        connection = initialize_database(self.db_path)
        disputes = [
            # In window, due earlier than the others, but evidence on file: tier 2.
            _dispute("DISP-WITH-EVIDENCE", "TXN-1", "2026-12-14T13:00:00Z", evidence=["E1"]),
            # In window, no evidence, due later than the one above: tier 1, so it ranks first.
            _dispute("DISP-NO-EVIDENCE", "TXN-2", "2026-12-14T20:00:00Z", evidence=[]),
            # Overdue, with evidence: tier 0.
            _dispute("DISP-OVERDUE", "TXN-3", "2026-12-14T06:00:00Z", evidence=["E9"]),
            # After the window: tier 3.
            _dispute("DISP-LATER", "TXN-4", "2026-12-20T00:00:00Z"),
        ]
        for txn_id in ("TXN-1", "TXN-2", "TXN-3", "TXN-4"):
            insert_transaction(connection, _transaction(txn_id))
        for dispute in disputes:
            insert_dispute(connection, dispute)
        set_metadata(connection, "as_of", "2026-12-14T12:00:00Z")
        connection.commit()
        connection.close()

    def tearDown(self):
        self._temporary.cleanup()

    def _queue(self, **kwargs):
        connection = open_readonly(self.db_path)
        try:
            return build_queue(connection, **kwargs)
        finally:
            connection.close()

    def test_tier_order_overrides_due_date_order(self):
        rows = self._queue(as_of=AS_OF)
        self.assertEqual(
            [row["dispute_id"] for row in rows],
            ["DISP-OVERDUE", "DISP-NO-EVIDENCE", "DISP-WITH-EVIDENCE", "DISP-LATER"],
        )
        self.assertEqual([row["priority_tier"] for row in rows], [0, 1, 2, 3])
        self.assertEqual(rows[1]["priority_reason"], "due inside the window, no evidence on file")

    def test_limit_applies_after_ranking(self):
        rows = self._queue(as_of=AS_OF, limit=2)
        self.assertEqual([row["dispute_id"] for row in rows], ["DISP-OVERDUE", "DISP-NO-EVIDENCE"])

    def test_at_risk_count_matches_demo_priority_flags(self):
        from data_pipeline.gold.dispute_queue import at_risk_count

        rows = self._queue(as_of=AS_OF)
        self.assertEqual(at_risk_count(rows), 3)
        self.assertEqual(at_risk_count(rows), sum(1 for row in rows if row["demo_priority"]))

    def test_tier_function_truth_table(self):
        from data_pipeline.gold.dispute_queue import priority_tier

        self.assertEqual(priority_tier(True, True, 0), 0)
        self.assertEqual(priority_tier(True, True, 3), 0)
        self.assertEqual(priority_tier(False, True, 0), 1)
        self.assertEqual(priority_tier(False, True, 1), 2)
        self.assertEqual(priority_tier(False, False, 0), 3)


if __name__ == "__main__":
    unittest.main()
