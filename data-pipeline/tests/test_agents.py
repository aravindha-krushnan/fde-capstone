"""Multi-agent case review tests (Requirement 2: orchestration with a shared case context).

Each test runs on a fresh copy of the seed database, so the real database is never changed.
Denial tests also check that the denial is written to the trace.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.agents.agents import PIPELINE, MerchantRiskAgent
from data_pipeline.agents.context import Finding, FindingError
from data_pipeline.agents.orchestrator import ORCHESTRATOR_TOOLS, review_case
from data_pipeline.agents.toolbox import WRITE_TOOLS, AgentToolBox, ToolBlocked
from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import GatewayDenied, handle

ANALYST = "agent.analyst"
SUPPORT = "agent.support"
MERCHANT = "agent.merchant"
ORDER = ["fraud_triage", "ring_investigation", "merchant_risk", "dispute"]


def _copy_database() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    store.grant_principal(path, ANALYST, "analyst")
    store.grant_principal(path, SUPPORT, "support_agent")
    store.grant_principal(path, MERCHANT, "merchant_user", merchant_id="M-20054")
    return path


def _case_ids(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [r[0] for r in connection.execute("SELECT case_id FROM cases ORDER BY member_count DESC, case_id")]
    finally:
        connection.close()


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self.db = _copy_database()
        self.cases = _case_ids(self.db)
        self.session = store.open_session(self.db, ANALYST)

    def _trace(self, run_id: str) -> list[sqlite3.Row]:
        connection = store.connect(self.db)
        try:
            return connection.execute("SELECT * FROM agent_trace WHERE run_id = ? ORDER BY trace_id", (run_id,)).fetchall()
        finally:
            connection.close()

    def test_runs_all_four_agents_in_order_over_one_case(self):
        result = review_case(self.db, self.session, self.cases[0])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["errors"], [])
        self.assertEqual([f["agent"] for f in result["findings"]], ORDER)
        self.assertEqual(result["actions_taken"], [])

    def test_dispute_agent_reads_the_ring_verdict_from_shared_context(self):
        # Shared context in use: linked_to_ring is non-zero only when the ring agent set ring_suspected.
        for case_id in self.cases:
            result = review_case(self.db, self.session, case_id)
            self.assertEqual(result["errors"], [], case_id)
            dispute = next(f for f in result["findings"] if f["agent"] == "dispute")
            open_count = dispute["values"]["open"]
            expected = open_count if result["verdict"]["ring_suspected"] else 0
            self.assertEqual(dispute["values"]["linked_to_ring"], expected, case_id)

    def test_review_is_deterministic(self):
        first = review_case(self.db, self.session, self.cases[0])["findings"]
        second = review_case(self.db, self.session, self.cases[0])["findings"]
        self.assertEqual(first, second)

    def test_findings_carry_no_customer_device_ip_or_card_values(self):
        connection = sqlite3.connect(self.db)
        try:
            sensitive = [r[0] for r in connection.execute(
                """
                SELECT DISTINCT v FROM (
                    SELECT customer_id AS v FROM transactions
                    UNION SELECT ip FROM transactions
                    UNION SELECT card_token FROM transactions
                ) WHERE v IS NOT NULL AND v != ''
                """
            )]
        finally:
            connection.close()
        self.assertTrue(sensitive)
        result = review_case(self.db, self.session, self.cases[0])
        dumped = repr(result["findings"]) + repr(result["verdict"])
        leaked = [value for value in sensitive if value in dumped]
        self.assertEqual(leaked, [])

    def test_trace_records_every_tool_call_and_no_arguments(self):
        result = review_case(self.db, self.session, self.cases[0])
        rows = self._trace(result["run_id"])
        self.assertEqual(len(rows), result["trace_steps"])
        self.assertTrue(all(r["outcome"] == "allowed" for r in rows))
        self.assertEqual({r["agent"] for r in rows}, {"orchestrator", *ORDER})
        columns = set(rows[0].keys())
        self.assertFalse(columns & {"args", "arguments", "result"})

    def test_support_agent_cannot_review_a_case(self):
        session = store.open_session(self.db, SUPPORT)
        with self.assertRaises(GatewayDenied):
            review_case(self.db, session, self.cases[0])
        rows = self._trace_for_principal(SUPPORT)
        self.assertEqual([(r["tool"], r["outcome"]) for r in rows], [("case_detail", "denied")])

    def test_merchant_user_cannot_review_a_case(self):
        session = store.open_session(self.db, MERCHANT)
        with self.assertRaises(GatewayDenied):
            review_case(self.db, session, self.cases[0])
        self.assertEqual(self._trace_for_principal(MERCHANT)[0]["outcome"], "denied")

    def test_revoked_session_is_refused_before_any_agent_runs(self):
        store.revoke_principal(self.db, ANALYST)
        with self.assertRaises(GatewayDenied):
            review_case(self.db, self.session, self.cases[0])

    def test_unknown_case_is_refused(self):
        with self.assertRaises(GatewayDenied):
            review_case(self.db, self.session, "CASE-0000000000000000")

    def test_a_failing_agent_degrades_the_review_and_the_others_still_run(self):
        with mock.patch.object(MerchantRiskAgent, "run", side_effect=GatewayDenied("simulated refusal")):
            result = review_case(self.db, self.session, self.cases[0])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["errors"], ["merchant_risk: simulated refusal"])
        self.assertEqual([f["agent"] for f in result["findings"]], ["fraud_triage", "ring_investigation", "dispute"])

    def _trace_for_principal(self, principal_id: str) -> list[sqlite3.Row]:
        connection = store.connect(self.db)
        try:
            return connection.execute(
                "SELECT * FROM agent_trace WHERE principal_id = ? ORDER BY trace_id", (principal_id,)
            ).fetchall()
        finally:
            connection.close()


class ToolAllowlists(unittest.TestCase):
    def test_no_agent_or_orchestrator_holds_a_write_tool(self):
        for agent in PIPELINE:
            self.assertFalse(agent.tools & WRITE_TOOLS, agent.name)
        self.assertFalse(ORCHESTRATOR_TOOLS & WRITE_TOOLS)

    def test_a_toolbox_refuses_to_be_built_with_a_write_tool(self):
        with self.assertRaises(ValueError):
            AgentToolBox(Path("unused.sqlite3"), "s", "p", "run", "CASE-0000000000000000", "x",
                         frozenset({"propose_action"}))

    def test_a_call_outside_the_allowlist_is_blocked_and_traced(self):
        db = _copy_database()
        session = store.open_session(db, ANALYST)
        box = AgentToolBox(db, session, ANALYST, "run-test0001", "CASE-0000000000000000", "fraud_triage",
                           frozenset({"lookup_transaction"}))
        with self.assertRaises(ToolBlocked):
            box.call("propose_action", {})
        connection = store.connect(db)
        try:
            row = connection.execute("SELECT tool, outcome FROM agent_trace WHERE run_id = 'run-test0001'").fetchone()
        finally:
            connection.close()
        self.assertEqual((row["tool"], row["outcome"]), ("propose_action", "blocked"))


class FindingGuards(unittest.TestCase):
    def test_a_raw_ip_is_refused_as_a_reference(self):
        with self.assertRaises(FindingError):
            Finding("x", "k", "summary", refs=("203.0.113.9",))

    def test_a_long_number_in_a_summary_is_refused(self):
        with self.assertRaises(FindingError):
            Finding("x", "k", "card 4111111111111111 seen", refs=())

    def test_tokens_are_accepted_as_references(self):
        finding = Finding("x", "k", "ok", refs=("TXN-0000001", "M-20054", "DEVICE-TOKEN-0000001", "DISP-0000001"))
        self.assertEqual(len(finding.refs), 4)


class GatewayTransactionScore(unittest.TestCase):
    def test_transaction_score_is_staff_only(self):
        db = _copy_database()
        merchant_session = store.open_session(db, MERCHANT)
        staff_session = store.open_session(db, ANALYST)
        with self.assertRaises(GatewayDenied):
            handle(db, merchant_session, "transaction_score", {"txn_id": "TXN-0000004"})
        result = handle(db, staff_session, "transaction_score", {"txn_id": "TXN-0000004"})["result"]
        self.assertIn("reason_codes", result)
        self.assertIsInstance(result["reason_codes"], list)


if __name__ == "__main__":
    unittest.main()
