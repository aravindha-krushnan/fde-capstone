"""Agent-to-agent communication tests (Requirement 2): a confirmed fraud case flags related disputes.

Each test runs on a fresh copy of the seed database. Denials are checked in the gateway audit log.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.agents import messaging
from data_pipeline.agents.messaging import MessagingError
from data_pipeline.agents.orchestrator import review_case
from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import GatewayDenied, handle

ANALYST = "a2a.analyst"
SUPPORT = "a2a.support"
MERCHANT = "a2a.merchant"
REASON = "Device ring confirmed by the investigation notes."


def _copy_database() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    store.grant_principal(path, ANALYST, "analyst")
    store.grant_principal(path, SUPPORT, "support_agent")
    store.grant_principal(path, MERCHANT, "merchant_user", merchant_id="M-20054")
    return path


def _case_with_open_disputes(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(
            """
            SELECT cm.case_id FROM case_members cm JOIN disputes d ON d.txn_id = cm.txn_id
            WHERE d.status = 'open' GROUP BY cm.case_id ORDER BY COUNT(*) DESC, cm.case_id LIMIT 1
            """
        ).fetchone()[0]
    finally:
        connection.close()


def _open_disputes_on_case(path: Path, case_id: str) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {r[0] for r in connection.execute(
            """
            SELECT d.dispute_id FROM disputes d JOIN case_members cm ON cm.txn_id = d.txn_id
            WHERE cm.case_id = ? AND d.status = 'open'
            """,
            (case_id,),
        )}
    finally:
        connection.close()


class _Base(unittest.TestCase):
    def setUp(self):
        self.db = _copy_database()
        self.case = _case_with_open_disputes(self.db)
        self.expected = _open_disputes_on_case(self.db, self.case)
        self.analyst = store.open_session(self.db, ANALYST)

    def _query(self, sql: str, params=()) -> list[sqlite3.Row]:
        connection = store.connect(self.db)
        try:
            messaging.ensure_schema(connection)
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def _flags(self) -> set[str]:
        return {r["dispute_id"] for r in self._query("SELECT dispute_id FROM dispute_flags WHERE case_id = ?", (self.case,))}

    def _decide(self, decision: str = "confirmed_fraud", session: str | None = None) -> dict:
        return handle(self.db, session or self.analyst, "decide_case",
                      {"case_id": self.case, "decision": decision, "reason": REASON})["result"]


class ConfirmedFraudFlagsDisputes(_Base):
    def test_confirmed_fraud_flags_exactly_the_open_disputes_on_the_case(self):
        self.assertTrue(self.expected, "fixture case must have open disputes")
        result = self._decide()
        self.assertEqual(self._flags(), self.expected)
        self.assertEqual(result["delivery"], {"delivered": 2, "failed": 0})

    def test_message_statuses_show_the_round_trip(self):
        self._decide()
        rows = {r["msg_type"]: (r["sender"], r["recipient"], r["status"]) for r in self._query(
            "SELECT msg_type, sender, recipient, status FROM agent_messages WHERE case_id = ?", (self.case,))}
        self.assertEqual(rows["case_confirmed_fraud"], ("fraud_triage", "dispute", "acknowledged"))
        self.assertEqual(rows["disputes_flagged"], ("dispute", "fraud_triage", "delivered"))

    def test_flagging_changes_no_dispute_status_or_outcome_and_no_other_table(self):
        before = [tuple(r) for r in self._query("SELECT dispute_id, status, outcome FROM disputes ORDER BY dispute_id")]
        txns_before = self._query("SELECT COUNT(*) FROM transactions")[0][0]
        cases_before = self._query("SELECT COUNT(*) FROM cases")[0][0]
        self._decide()
        after = [tuple(r) for r in self._query("SELECT dispute_id, status, outcome FROM disputes ORDER BY dispute_id")]
        self.assertEqual(before, after)
        self.assertEqual(self._query("SELECT COUNT(*) FROM transactions")[0][0], txns_before)
        self.assertEqual(self._query("SELECT COUNT(*) FROM cases")[0][0], cases_before)

    def test_replay_writes_nothing_new(self):
        self._decide()
        flags = self._flags()
        self.assertEqual(messaging.dispatch(self.db), {"delivered": 0, "failed": 0})
        self.assertEqual(self._flags(), flags)
        connection = store.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM agent_messages WHERE case_id = ?", (self.case,)).fetchone()[0], 2)
        finally:
            connection.close()

    def test_a_case_cannot_be_decided_twice(self):
        self._decide()
        with self.assertRaises(GatewayDenied):
            self._decide()
        with self.assertRaises(GatewayDenied):
            self._decide("false_positive")

    def test_false_positive_queues_no_message_and_flags_nothing(self):
        result = self._decide("false_positive")
        self.assertFalse(result["message_queued"])
        self.assertEqual(result["delivery"], {"delivered": 0, "failed": 0})
        self.assertEqual(self._flags(), set())

    def test_dispute_agent_review_reports_the_flags(self):
        self._decide()
        result = review_case(self.db, self.analyst, self.case)
        dispute = next(f for f in result["findings"] if f["agent"] == "dispute")
        self.assertEqual(dispute["values"]["confirmed_fraud_flagged"], len(self.expected))
        self.assertEqual(result["status"], "complete")

    def test_staff_see_the_flag_and_the_owning_merchant_never_does(self):
        self._decide()
        dispute_id = sorted(self.expected)[0]
        staff = handle(self.db, self.analyst, "get_dispute", {"dispute_id": dispute_id})["result"]
        self.assertEqual(staff["fraud_flags"], [{"flag": "linked_confirmed_fraud", "case_id": self.case}])
        owner = self._query(
            "SELECT t.merchant_id FROM disputes d JOIN transactions t ON t.txn_id = d.txn_id WHERE d.dispute_id = ?",
            (dispute_id,))[0][0]
        store.grant_principal(self.db, "a2a.owner", "merchant_user", merchant_id=owner)
        owner_session = store.open_session(self.db, "a2a.owner")
        merchant = handle(self.db, owner_session, "get_dispute", {"dispute_id": dispute_id})["result"]
        self.assertNotIn("fraud_flags", merchant)
        other_session = store.open_session(self.db, MERCHANT)
        if owner != "M-20054":
            with self.assertRaises(GatewayDenied):
                handle(self.db, other_session, "get_dispute", {"dispute_id": dispute_id})


class RefusalsAndFailures(_Base):
    def test_support_agent_and_merchant_user_cannot_decide(self):
        for principal in (SUPPORT, MERCHANT):
            session = store.open_session(self.db, principal)
            with self.assertRaises(GatewayDenied):
                self._decide(session=session)
        self.assertEqual(self._query("SELECT COUNT(*) FROM case_decisions")[0][0], 0)
        self.assertEqual(self._flags(), set())

    def test_an_unknown_decision_or_case_is_refused(self):
        with self.assertRaises(GatewayDenied):
            handle(self.db, self.analyst, "decide_case", {"case_id": self.case, "decision": "maybe", "reason": REASON})
        with self.assertRaises(GatewayDenied):
            handle(self.db, self.analyst, "decide_case",
                   {"case_id": "CASE-0000000000000000", "decision": "confirmed_fraud", "reason": REASON})

    def test_a_route_outside_the_allowlist_is_refused(self):
        connection = store.connect(self.db)
        try:
            messaging.ensure_schema(connection)
            with self.assertRaises(MessagingError):
                messaging.publish(connection, self.case, "case_confirmed_fraud", "dispute", "ring_investigation", {})
            with self.assertRaises(MessagingError):
                messaging.publish(connection, self.case, "disputes_flagged", "fraud_triage", "dispute", {"flagged": 1})
        finally:
            connection.close()

    def test_a_failed_delivery_rolls_back_then_a_retry_flags_once(self):
        def partial_then_fail(connection, message):
            # Writes one flag, then fails. The rollback must remove it.
            connection.execute(
                "INSERT INTO dispute_flags (dispute_id, case_id, flag, message_id, created_at) "
                "VALUES (?, ?, 'linked_confirmed_fraud', ?, '2026-12-17T00:00:00Z')",
                (sorted(self.expected)[0], message.case_id, message.message_id),
            )
            raise RuntimeError("simulated delivery failure")

        with mock.patch.dict(messaging.HANDLERS, {"case_confirmed_fraud": partial_then_fail}):
            result = self._decide()
        self.assertEqual(result["delivery"], {"delivered": 0, "failed": 1})
        self.assertEqual(self._flags(), set())
        failed = self._query("SELECT status, attempts, last_error FROM agent_messages WHERE msg_type = 'case_confirmed_fraud'")[0]
        self.assertEqual((failed["status"], failed["attempts"], failed["last_error"]),
                         ("failed", 1, "RuntimeError"))

        self.assertEqual(messaging.dispatch(self.db), {"delivered": 2, "failed": 0})
        self.assertEqual(self._flags(), self.expected)

    def test_a_message_that_keeps_failing_stops_after_the_attempt_limit(self):
        def always_fail(connection, message):
            raise RuntimeError("simulated")

        with mock.patch.dict(messaging.HANDLERS, {"case_confirmed_fraud": always_fail}):
            self._decide()
            for _ in range(messaging.MAX_ATTEMPTS + 2):
                messaging.dispatch(self.db)
        row = self._query("SELECT status, attempts FROM agent_messages WHERE msg_type = 'case_confirmed_fraud'")[0]
        self.assertEqual((row["status"], row["attempts"]), ("failed", messaging.MAX_ATTEMPTS))


if __name__ == "__main__":
    unittest.main()
