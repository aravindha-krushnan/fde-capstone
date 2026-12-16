"""Idempotency for decision routes (W7, requirement R10).

Each test runs in-process through api.app.dispatch() on a fresh copy of the seed database. Covers the
contract in data_pipeline/api/idempotency.py: required key, replay with the stored response, conflict on a
different request, release after a refusal, pending claims, the leak gate on stored responses, session
scope, and the /v1/tools/ route closing the bypass.
"""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.api import idempotency
from data_pipeline.api.app import dispatch, prepare_schema
from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store


class DecisionIdempotency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
        shutil.copy(DATABASE_PATH, cls.db)
        prepare_schema(cls.db)
        c = sqlite3.connect(cls.db)
        cls.merchants = [r[0] for r in c.execute(
            "SELECT DISTINCT merchant_id FROM transactions ORDER BY merchant_id LIMIT 8")]
        c.close()
        for principal, role in [("analyst.ravi", "analyst"), ("approver.amit", "approver"),
                                ("approver.bela", "approver"), ("analyst.jo", "analyst")]:
            store.grant_principal(cls.db, principal, role)
        cls.sessions = {p: store.open_session(cls.db, p) for p in
                        ["analyst.ravi", "approver.amit", "approver.bela", "analyst.jo"]}

    def req(self, method, path, who, body=None, key=None, raw=None):
        headers = {"content-type": "application/json", "x-session-id": self.sessions[who]}
        if key is not None:
            headers["idempotency-key"] = key
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        return dispatch(self.db, method, path, headers, data)

    def propose(self, merchant, key):
        body = {
            "action_type": "payout_hold", "target": merchant, "reason": "Hold while evidence is reviewed.",
            "expected_impact": "Payouts paused until a second approver decides.",
            "rollback_plan": "Release the hold through the approval workflow.", "idempotency_key": key,
        }
        response = self.req("POST", "/v1/actions", "analyst.ravi", body, key)
        self.assertEqual(response.status, 201, response.body)
        return response.json()["action_id"]

    def approve_path(self, action_id):
        return f"/v1/actions/{action_id}/approve"

    def test_decision_needs_an_idempotency_key(self):
        action_id = self.propose(self.merchants[0], "need-key-0001")
        self.assertEqual(self.req("POST", self.approve_path(action_id), "approver.amit").status, 400)
        self.assertEqual(self.req("POST", self.approve_path(action_id), "approver.amit", key="short").status, 422)

    def test_tools_route_needs_the_same_key(self):
        action_id = self.propose(self.merchants[1], "tool-key-0001")
        response = self.req("POST", "/v1/tools/approve_action", "approver.amit", {"action_id": action_id})
        self.assertEqual(response.status, 400)

    def test_replay_returns_stored_response_without_running_again(self):
        action_id = self.propose(self.merchants[2], "replay-0001")
        first = self.req("POST", self.approve_path(action_id), "approver.amit", key="approve-replay-1")
        self.assertEqual((first.status, first.json()["status"]), (200, "proposed"))
        self.assertNotIn(idempotency.REPLAY_HEADER, first.headers)
        second = self.req("POST", self.approve_path(action_id), "approver.amit", key="approve-replay-1")
        self.assertEqual(second.status, 200)
        self.assertEqual(second.headers.get(idempotency.REPLAY_HEADER), "true")
        self.assertEqual(second.body, first.body)
        # The action was approved once: one approval recorded, state still 'proposed'.
        c = sqlite3.connect(self.db)
        try:
            status = c.execute("SELECT status FROM privileged_actions WHERE action_id = ?", (action_id,)).fetchone()[0]
        finally:
            c.close()
        self.assertEqual(status, "proposed")

    def test_key_is_scoped_to_its_route(self):
        # The same key on another action's route is a separate request: it runs, and is not a replay.
        first_id = self.propose(self.merchants[3], "scope-0001")
        second_id = self.propose(self.merchants[4], "scope-0002")
        self.assertEqual(self.req("POST", self.approve_path(first_id), "approver.amit", key="same-key-0001").status, 200)
        response = self.req("POST", self.approve_path(second_id), "approver.amit", key="same-key-0001")
        self.assertEqual(response.status, 200)
        self.assertIsNone(response.headers.get(idempotency.REPLAY_HEADER))

    def test_same_key_with_a_different_body_is_a_conflict(self):
        action_id = self.propose(self.merchants[5], "reject-body-01")
        path = f"/v1/actions/{action_id}/reject"
        self.assertEqual(self.req("POST", path, "approver.amit", {"reason": "first reason here"},
                                  key="reject-key-0001").status, 200)
        response = self.req("POST", path, "approver.amit", {"reason": "second reason here"},
                            key="reject-key-0001")
        self.assertEqual(response.status, 422)

    def test_refusal_releases_the_key_for_a_corrected_retry(self):
        action_id = self.propose(self.merchants[6], "release-0001")
        refused = self.req("POST", self.approve_path(action_id), "analyst.ravi", key="release-key-01")
        self.assertEqual(refused.status, 403)
        retry = self.req("POST", self.approve_path(action_id), "approver.amit", key="release-key-01")
        self.assertEqual(retry.status, 200)
        self.assertIsNone(retry.headers.get(idempotency.REPLAY_HEADER))

    def test_other_session_cannot_replay_a_stored_response(self):
        action_id = self.propose(self.merchants[7], "session-0001")
        self.assertEqual(self.req("POST", self.approve_path(action_id), "approver.amit",
                                  key="session-key-01").status, 200)
        other = self.req("POST", self.approve_path(action_id), "analyst.jo", key="session-key-01")
        self.assertNotEqual(other.status, 200)
        self.assertIsNone(other.headers.get(idempotency.REPLAY_HEADER))

    def test_pending_claim_returns_409_until_released(self):
        action_id = self.propose(self.merchants[0], "pending-0001")
        path = self.approve_path(action_id)
        scope = f"{self.sessions['approver.bela']}:{path}"
        claim = idempotency.claim(self.db, scope, "pending-key-01", b"")
        self.assertEqual(claim.state, "new")
        self.assertEqual(self.req("POST", path, "approver.bela", key="pending-key-01").status, 409)
        idempotency.release(self.db, scope, "pending-key-01")
        self.assertEqual(self.req("POST", path, "approver.bela", key="pending-key-01").status, 200)

    def test_stored_response_with_a_sensitive_value_is_not_replayed(self):
        scope = "leak-scope-test"
        self.assertEqual(idempotency.claim(self.db, scope, "leak-key-0001", b"").state, "new")
        idempotency.finish(self.db, scope, "leak-key-0001", 200, '{"note": "card 4111 1111 1111 1111"}')
        self.assertEqual(idempotency.claim(self.db, scope, "leak-key-0001", b"").state, "unstored")

    def test_claim_records_no_request_body(self):
        scope = "body-scope-test"
        idempotency.claim(self.db, scope, "body-key-0001", b'{"reason": "private text"}')
        c = sqlite3.connect(self.db)
        try:
            row = c.execute("SELECT * FROM idempotency_keys WHERE route = ? AND idem_key = ?",
                            (scope, "body-key-0001")).fetchone()
            columns = [d[0] for d in c.execute("SELECT * FROM idempotency_keys LIMIT 0").description]
        finally:
            c.close()
        self.assertNotIn("private text", " ".join(str(v) for v in row))
        self.assertNotIn("request_body", columns)

    def test_chat_needs_an_idempotency_key(self):
        self.assertEqual(self.req("POST", "/v1/chat", "analyst.ravi", {"message": "hello there"}).status, 400)

    def test_chat_replay_returns_the_stored_answer(self):
        body = {"message": "hello there"}
        first = self.req("POST", "/v1/chat", "analyst.ravi", body, key="chat-replay-01")
        self.assertEqual(first.status, 200)
        second = self.req("POST", "/v1/chat", "analyst.ravi", body, key="chat-replay-01")
        self.assertEqual(second.headers.get(idempotency.REPLAY_HEADER), "true")
        self.assertEqual(second.body, first.body)

    def test_chat_same_key_with_a_different_message_is_a_conflict(self):
        self.assertEqual(self.req("POST", "/v1/chat", "analyst.ravi", {"message": "hello there"},
                                  key="chat-conflict-01").status, 200)
        response = self.req("POST", "/v1/chat", "analyst.ravi", {"message": "hello again"}, key="chat-conflict-01")
        self.assertEqual(response.status, 422)

    def test_draft_tool_needs_an_idempotency_key(self):
        response = self.req("POST", "/v1/tools/draft_dispute", "analyst.ravi", {"dispute_id": "DISP-0000001"})
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
