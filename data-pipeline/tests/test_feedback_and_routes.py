"""Feedback loop (candidate alert budget) and the REST routes for the UI.

Runs on copies of the seed database (tests/seed_copy.py). No model call is made: the draft route is only
tested for its header check, and the feedback minimums are lowered where a test needs a proposal.
"""

import json
import sqlite3
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from data_pipeline.agents import messaging  # noqa: E402
from data_pipeline.api.app import dispatch, prepare_schema  # noqa: E402
from data_pipeline.feedback import loop  # noqa: E402
from data_pipeline.gateway import store  # noqa: E402
from data_pipeline.gateway.gateway import GatewayDenied, handle  # noqa: E402
from seed_copy import seed_copy  # noqa: E402


def _rows(db, sql, params=()):
    c = sqlite3.connect(db)
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()


class FeedbackLoop(unittest.TestCase):
    def setUp(self):
        self.db = seed_copy()

    def _decide_all(self, count=None):
        """Record a decision per case, agreeing with the ground truth of its members (a test label rule)."""
        cases = _rows(self.db, "SELECT case_id FROM cases ORDER BY case_id")
        if count is not None:
            cases = cases[:count]
        for (case_id,) in cases:
            fraud = _rows(self.db, """SELECT AVG(t.gt_fraud) FROM case_members cm
                                      JOIN transactions t ON t.txn_id = cm.txn_id WHERE cm.case_id = ?""",
                          (case_id,))[0][0] or 0
            decision = "confirmed_fraud" if fraud >= 0.5 else "false_positive"
            messaging.record_decision(self.db, case_id, decision, "analyst.label", "Labelled in a test run.")
        return len(cases)

    def test_no_decisions_means_no_proposal(self):
        self.assertEqual(loop.propose(self.db, "system")["status"], "insufficient_labels")
        self.assertEqual(loop.summary(self.db)["decided_cases"], 0)

    def test_summary_reports_dispute_outcomes_as_reported_not_as_labels(self):
        summary = loop.summary(self.db)
        self.assertEqual(summary["dispute_outcomes_reported_not_labels"],
                         {"won": _rows(self.db, "SELECT COUNT(*) FROM disputes WHERE outcome='won'")[0][0],
                          "lost": _rows(self.db, "SELECT COUNT(*) FROM disputes WHERE outcome='lost'")[0][0]})
        self.assertEqual(summary["labelled_transactions"], 0)

    def test_a_decision_on_a_case_labels_its_members(self):
        self._decide_all(count=1)
        summary = loop.summary(self.db)
        self.assertEqual(summary["decided_cases"], 1)
        self.assertGreater(summary["labelled_transactions"], 0)

    def test_proposal_is_stored_only_when_it_meets_the_minimums_and_beats_the_current_budget(self):
        self._decide_all()
        with mock.patch.object(loop, "MIN_LABELLED_CASES", 4), mock.patch.object(loop, "MIN_HOLDOUT_POSITIVES", 1):
            result = loop.propose(self.db, "proposer.system")
        self.assertIn(result["status"], ("proposed", "no_improvement"))
        if result["status"] == "proposed":
            self.assertGreater(result["holdout_f1_candidate"], result["holdout_f1_current"])
            self.assertEqual(len(loop.list_candidates(self.db)), 1)
        else:
            self.assertEqual(loop.list_candidates(self.db), [])

    def test_the_proposer_cannot_approve_their_own_candidate(self):
        candidate = self._stored_candidate()
        with self.assertRaises(loop.FeedbackError):
            loop.decide(self.db, candidate, "approve", "proposer.system", "Looks right to me.")

    def test_approval_sets_the_active_budget_and_a_second_decision_is_refused(self):
        candidate = self._stored_candidate()
        budget = _rows(self.db, "SELECT candidate_budget FROM feedback_candidates WHERE candidate_id = ?",
                       (candidate,))[0][0]
        result = loop.decide(self.db, candidate, "approve", "senior.kim", "Holdout gain is real.")
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["active_alert_budget"], budget)
        with self.assertRaises(loop.FeedbackError):
            loop.decide(self.db, candidate, "reject", "senior.lee", "Changing my mind.")

    def test_rejection_keeps_the_current_budget(self):
        candidate = self._stored_candidate()
        result = loop.decide(self.db, candidate, "reject", "senior.lee", "Not enough cases yet.")
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["active_alert_budget"], loop.ALERT_BUDGET)

    def test_unknown_candidate_is_refused(self):
        with self.assertRaises(loop.FeedbackError):
            loop.decide(self.db, 999999, "approve", "senior.kim", "No such candidate.")

    def _stored_candidate(self):
        """Insert a proposal directly, so the decision rules can be tested without the label minimums."""
        c = sqlite3.connect(self.db)
        try:
            c.executescript(loop.SCHEMA)
            cursor = c.execute(
                """INSERT INTO feedback_candidates (proposed_at, proposed_by, current_budget, candidate_budget,
                   labelled_cases, holdout_f1_current, holdout_f1_candidate, status)
                   VALUES ('2026-12-16T00:00:00Z', 'proposer.system', 0.25, 0.3, 40, 0.5, 0.6, 'proposed')""")
            c.commit()
            return cursor.lastrowid
        finally:
            c.close()


class GatewayThresholdRoles(unittest.TestCase):
    def setUp(self):
        self.db = seed_copy()
        for name, role in (("analyst.ravi", "analyst"), ("approver.amit", "approver"),
                           ("senior.kim", "senior_approver")):
            store.grant_principal(self.db, name, role)
        self.sessions = {n: store.open_session(self.db, n) for n in ("analyst.ravi", "approver.amit", "senior.kim")}

    def test_only_a_senior_approver_can_decide_a_threshold(self):
        helper = FeedbackLoop()
        helper.db = self.db
        candidate_id = helper._stored_candidate()
        for who in ("analyst.ravi", "approver.amit"):
            with self.assertRaises(GatewayDenied):
                handle(self.db, self.sessions[who], "decide_threshold",
                       {"candidate_id": candidate_id, "decision": "approve", "reason": "Trying to approve."})
        result = handle(self.db, self.sessions["senior.kim"], "decide_threshold",
                        {"candidate_id": candidate_id, "decision": "approve", "reason": "Holdout gain is real."})
        self.assertEqual(result["result"]["status"], "approved")

    def test_analysts_can_read_the_summary_and_proposals(self):
        handle(self.db, self.sessions["analyst.ravi"], "feedback_summary", {})
        handle(self.db, self.sessions["analyst.ravi"], "list_threshold_candidates", {})


class FeedbackRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = seed_copy()
        prepare_schema(cls.db)
        c = sqlite3.connect(cls.db)
        cls.txn = c.execute("SELECT txn_id FROM transactions WHERE txn_id LIKE 'TXN-%' ORDER BY txn_id LIMIT 1").fetchone()[0]
        cls.case = c.execute("SELECT case_id FROM cases ORDER BY case_id LIMIT 1").fetchone()[0]
        cls.dispute = c.execute("SELECT dispute_id FROM disputes ORDER BY dispute_id LIMIT 1").fetchone()[0]
        cls.merchant = c.execute("SELECT merchant_id FROM transactions GROUP BY merchant_id ORDER BY COUNT(*) DESC LIMIT 1").fetchone()[0]
        c.close()
        grants = [("analyst.ravi", "analyst", None), ("senior.kim", "senior_approver", None),
                  ("merchant.own", "merchant_user", cls.merchant)]
        for principal, role, merchant in grants:
            store.grant_principal(cls.db, principal, role, merchant)
        cls.sessions = {p: store.open_session(cls.db, p) for p, _, _ in grants}

    def call(self, method, path, who="analyst.ravi", body=None, key=None):
        headers = {"content-type": "application/json", "x-session-id": self.sessions[who]}
        if key:
            headers["idempotency-key"] = key
        data = json.dumps(body).encode() if body is not None else b""
        response = dispatch(self.db, method, path, headers, data)
        return response.status, (response.json() if response.body and response.content_type.startswith("application/json") else response.body)

    def test_transaction_and_score_routes_return_the_gateway_result(self):
        status, body = self.call("GET", f"/v1/transactions/{self.txn}")
        self.assertEqual(status, 200)
        self.assertEqual(body["txn_id"], self.txn)
        status, _ = self.call("GET", f"/v1/transactions/{self.txn}/score")
        self.assertEqual(status, 200)

    def test_dispute_and_evidence_routes(self):
        self.assertEqual(self.call("GET", f"/v1/disputes/{self.dispute}")[0], 200)
        self.assertEqual(self.call("GET", f"/v1/disputes/{self.dispute}/evidence")[0], 200)

    def test_merchant_risk_route_and_literal_route_order(self):
        status, body = self.call("GET", "/v1/merchants/risk")
        self.assertEqual(status, 200)
        status, body = self.call("GET", f"/v1/merchants/{self.merchant}/risk")
        self.assertEqual(status, 200)

    def test_a_merchant_user_cannot_read_another_merchants_profile(self):
        status, _ = self.call("GET", "/v1/merchants/M-99999", who="merchant.own")
        self.assertIn(status, (403, 422))

    def test_ops_metrics_and_feedback_summary_routes(self):
        status, body = self.call("GET", "/v1/ops/metrics")
        self.assertEqual(status, 200)
        self.assertIn("alert_budget_active", body["alerts"])
        self.assertEqual(self.call("GET", "/v1/feedback/summary")[0], 200)

    def test_drift_check_is_post_only(self):
        self.assertEqual(self.call("GET", "/v1/drift/check")[0], 405)

    def test_keyed_writes_refuse_a_missing_key(self):
        self.assertEqual(self.call("POST", f"/v1/disputes/{self.dispute}/draft")[0], 400)
        self.assertEqual(self.call("POST", "/v1/feedback/proposals")[0], 400)
        self.assertEqual(self.call("POST", f"/v1/cases/{self.case}/review")[0], 400)

    def test_a_proposal_with_no_labels_is_answered_and_a_replay_is_stored(self):
        key = "prop-" + uuid.uuid4().hex[:16]
        status, body = self.call("POST", "/v1/feedback/proposals", key=key)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "insufficient_labels")
        status, _ = self.call("POST", "/v1/feedback/proposals", key=key)
        self.assertEqual(status, 200)

    def test_a_non_numeric_candidate_id_is_refused_before_the_gateway(self):
        status, body = self.call("POST", "/v1/feedback/proposals/abc/decision", who="senior.kim",
                                 body={"decision": "approve", "reason": "Holdout gain is real."},
                                 key="dec-" + uuid.uuid4().hex[:12])
        self.assertEqual(status, 422)

    def test_a_case_decision_route_writes_once_and_refuses_a_second_decision(self):
        status, body = self.call("POST", f"/v1/cases/{self.case}/decision", who="analyst.ravi",
                                 body={"decision": "false_positive", "reason": "Customer confirmed the spend."},
                                 key="case-" + uuid.uuid4().hex[:12])
        self.assertEqual(status, 200)
        status, _ = self.call("POST", f"/v1/cases/{self.case}/decision", who="analyst.ravi",
                              body={"decision": "confirmed_fraud", "reason": "Changing the decision now."},
                              key="case-" + uuid.uuid4().hex[:12])
        self.assertEqual(status, 403)

    def test_review_route_runs_the_read_only_agents(self):
        status, body = self.call("POST", f"/v1/cases/{self.case}/review", key="rev-" + uuid.uuid4().hex[:12])
        self.assertEqual(status, 200)
        self.assertIn(body["status"], ("complete", "partial"))
        self.assertEqual(body["actions_taken"], [])

    def test_unknown_paths_are_404_and_wrong_methods_are_405(self):
        self.assertEqual(self.call("GET", "/v1/nothing-here")[0], 404)
        self.assertEqual(self.call("DELETE", f"/v1/disputes/{self.dispute}")[0], 405)


if __name__ == "__main__":
    unittest.main()
