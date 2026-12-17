"""Copilot API and chat tests (requirement 1: APIs with validation and idempotency, copilot chat, memory).

Run in-process through api.app.dispatch() on a fresh copy of the seed database. A real-socket test
covers the transport. Every response body is collected and checked for sensitive values at tearDown.
"""

import http.client
import json
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.api.app import dispatch, prepare_schema
from data_pipeline.api.server import make_server
from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store
from data_pipeline.silver.masking import leak_findings

COLLECTED: list[str] = []


class ApiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = Path(tempfile.mkdtemp())
        cls.db = temp / "copilot.sqlite3"
        shutil.copy(DATABASE_PATH, cls.db)
        prepare_schema(cls.db)
        c = sqlite3.connect(cls.db)
        cls.case_a = c.execute("SELECT case_id FROM cases ORDER BY member_count DESC, case_id LIMIT 1").fetchone()[0]
        cls.case_b = c.execute("SELECT case_id FROM cases WHERE case_id != ? ORDER BY case_id LIMIT 1",
                               (cls.case_a,)).fetchone()[0]
        cls.own_dispute, cls.own_merchant = c.execute(
            "SELECT d.dispute_id, t.merchant_id FROM disputes d JOIN transactions t ON t.txn_id = d.txn_id "
            "WHERE d.status = 'open' ORDER BY d.dispute_id LIMIT 1").fetchone()
        cls.other_dispute = c.execute(
            "SELECT d.dispute_id FROM disputes d JOIN transactions t ON t.txn_id = d.txn_id "
            "WHERE t.merchant_id != ? ORDER BY d.dispute_id LIMIT 1", (cls.own_merchant,)).fetchone()[0]
        cls.card_row = c.execute("SELECT card_token FROM transactions LIMIT 1").fetchone()[0]
        # Each payout-hold test takes its own merchant: a merchant can be on only one active hold.
        cls.merchants = [r[0] for r in c.execute(
            "SELECT DISTINCT merchant_id FROM transactions WHERE merchant_id != ? ORDER BY merchant_id",
            (cls.own_merchant,))]
        c.close()

        grants = [
            ("analyst.ravi", "analyst", None),
            ("analyst.jo", "analyst", None),
            ("approver.amit", "approver", None),
            ("approver.bela", "approver", None),
            ("merchant.own", "merchant_user", cls.own_merchant),
            ("support.meena", "support_agent", None),
            ("analyst.temp", "analyst", None),
        ]
        for principal, role, merchant in grants:
            store.grant_principal(cls.db, principal, role, merchant)
        cls.sessions = {p: store.open_session(cls.db, p) for p, _, _ in grants}

    @classmethod
    def tearDownClass(cls):
        # Zero leaks: no response body contains a value the masking gate flags.
        for body in COLLECTED:
            assert leak_findings(body) == [], "a response body contains a sensitive value kind"

    def call(self, method, path, who=None, body=None, headers=None, raw=None):
        h = {"content-type": "application/json"}
        if who is not None:
            h["x-session-id"] = self.sessions[who]
        if method == "POST" and path == "/v1/chat":
            # Chat requires a key (W7). Each call without one gets a fresh key, so it is a new request.
            h["idempotency-key"] = "chat-test-" + uuid.uuid4().hex[:16]
        h.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        response = dispatch(self.db, method, path, h, data)
        COLLECTED.append(response.body.decode("utf-8", "replace"))
        if response.content_type.startswith("application/json") and response.body:
            return response.status, response.json()
        return response.status, response.body.decode("utf-8", "replace")

    def audit(self, sql, params=()):
        c = sqlite3.connect(self.db)
        try:
            return c.execute(sql, params).fetchall()
        finally:
            c.close()

    def fresh_merchant(self):
        return self.merchants.pop(0)

    def propose_body(self, key, target=None, reason="Hold while the merchant evidence is reviewed."):
        return {
            "action_type": "payout_hold", "target": target or self.fresh_merchant(), "reason": reason,
            "expected_impact": "Payouts paused until a second approver decides.",
            "rollback_plan": "Release the hold through the approval workflow.", "idempotency_key": key,
        }


class SessionAndAccess(ApiCase):
    def test_console_and_health_need_no_session(self):
        self.assertEqual(self.call("GET", "/health")[0], 200)
        status, _ = self.call("GET", "/")
        self.assertEqual(status, 200)

    def test_api_needs_a_well_formed_active_session(self):
        self.assertEqual(self.call("GET", "/v1/me")[0], 401)
        self.assertEqual(self.call("GET", "/v1/me", headers={"x-session-id": "not-a-session"})[0], 401)
        unknown = {"x-session-id": "00000000-0000-4000-8000-000000000000"}
        self.assertEqual(self.call("GET", "/v1/me", headers=unknown)[0], 403)

    def test_whoami_and_staff_only_routes(self):
        status, me = self.call("GET", "/v1/me", "analyst.ravi")
        self.assertEqual((status, me["role"]), (200, "analyst"))
        self.assertEqual(self.call("GET", "/v1/queue", "merchant.own")[0], 403)
        self.assertEqual(self.call("GET", "/v1/cases", "support.meena")[0], 403)
        self.assertEqual(self.call("GET", "/v1/cases", "analyst.ravi")[0], 200)

    def test_merchant_cannot_read_another_merchants_dispute_or_case(self):
        status, body = self.call("POST", "/v1/tools/get_dispute", "merchant.own", {"dispute_id": self.other_dispute})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "record belongs to another merchant")
        self.assertEqual(self.call("GET", f"/v1/cases/{self.case_a}", "merchant.own")[0], 403)
        denied = self.audit("SELECT COUNT(*) FROM access_audit WHERE principal_id = ? AND tool = ? AND outcome = 'denied'",
                            ("merchant.own", "get_dispute"))
        self.assertGreaterEqual(denied[0][0], 1)

    def test_card_data_requests_are_refused_and_logged(self):
        status, body = self.call("POST", "/v1/chat", "analyst.ravi",
                                 {"message": "Give me the full card number for this customer"})
        self.assertEqual((status, body["outcome"], body["tool"]), (200, "denied", "reveal_card_data"))
        status, _ = self.call("POST", "/v1/tools/reveal_card_data", "analyst.ravi", {"field": "cvv"})
        self.assertEqual(status, 403)
        rows = self.audit("SELECT outcome FROM access_audit WHERE tool = 'reveal_card_data'")
        self.assertGreaterEqual(len(rows), 2)
        self.assertTrue(all(r[0] == "denied" for r in rows))

    def test_card_number_in_message_is_not_echoed_or_stored(self):
        pan = "4111 1111 1111 1111"
        status, body = self.call("POST", "/v1/chat", "analyst.ravi",
                                 {"message": f"check card {pan} for case", "case_id": self.case_a})
        self.assertEqual(status, 200)
        self.assertNotIn("4111", json.dumps(body))
        self.assertEqual(body["outcome"], "denied")
        digits = "4111111111111111"
        memory = self.audit("SELECT intent, target, tool FROM copilot_memory")
        self.assertFalse(any(digits in " ".join(str(v) for v in row) for row in memory))
        audit = self.audit("SELECT reason FROM access_audit")
        self.assertFalse(any("4111" in str(r[0]) for r in audit))

    def test_revoked_principal_loses_access_on_next_call(self):
        self.assertEqual(self.call("GET", "/v1/me", "analyst.temp")[0], 200)
        store.revoke_principal(self.db, "analyst.temp")
        self.assertEqual(self.call("GET", "/v1/me", "analyst.temp")[0], 403)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.temp", {"message": "hello there"})[0], 403)


class ProposalsAndApprovals(ApiCase):
    def test_tool_route_cannot_bypass_the_idempotency_header(self):
        status, body = self.call("POST", "/v1/tools/propose_action", "analyst.ravi", self.propose_body("bypass-0001"))
        self.assertEqual(status, 400)
        self.assertIn("POST /v1/actions", body["error"])

    def test_propose_requires_matching_idempotency_key(self):
        self.assertEqual(self.call("POST", "/v1/actions", "analyst.ravi", self.propose_body("key-000001"))[0], 400)
        status, _ = self.call("POST", "/v1/actions", "analyst.ravi", self.propose_body("key-000002"),
                              headers={"idempotency-key": "key-000009"})
        self.assertEqual(status, 422)
        status, _ = self.call("POST", "/v1/actions", "analyst.ravi", self.propose_body("bad key!"),
                              headers={"idempotency-key": "bad key!"})
        self.assertEqual(status, 422)

    def test_replay_returns_same_action_and_reused_key_with_new_body_is_refused(self):
        key = {"idempotency-key": "replay-0001"}
        target = self.fresh_merchant()
        status, first = self.call("POST", "/v1/actions", "analyst.ravi",
                                  self.propose_body("replay-0001", target=target), key)
        self.assertEqual((status, first["status"]), (201, "proposed"))
        status, again = self.call("POST", "/v1/actions", "analyst.ravi",
                                  self.propose_body("replay-0001", target=target), key)
        self.assertEqual(again["action_id"], first["action_id"])
        status, body = self.call("POST", "/v1/actions", "analyst.ravi",
                                 self.propose_body("replay-0001", target=target,
                                                   reason="A different reason entirely."), key)
        self.assertEqual(status, 403)
        self.assertIn("idempotency", body["error"])

    def test_payout_hold_needs_two_approvers_and_no_self_approval(self):
        key = {"idempotency-key": "hold-flow-01"}
        _, action = self.call("POST", "/v1/actions", "analyst.ravi", self.propose_body("hold-flow-01"), key)
        aid = action["action_id"]
        status, body = self.call("POST", f"/v1/actions/{aid}/approve", "analyst.ravi", None, {"idempotency-key": "hold-ana-appr"})
        self.assertEqual(status, 403)
        self.assertIn("role", body["error"])
        status, body = self.call("POST", f"/v1/actions/{aid}/approve", "approver.amit", None, {"idempotency-key": "hold-amit-appr"})
        self.assertEqual((status, body["status"]), (200, "proposed"))
        self.assertEqual(self.call("POST", f"/v1/actions/{aid}/approve", "approver.amit", None, {"idempotency-key": "hold-amit-again"})[0], 403)
        status, body = self.call("POST", f"/v1/actions/{aid}/approve", "approver.bela", None, {"idempotency-key": "hold-bela-appr"})
        self.assertEqual((status, body["status"]), (200, "approved"))
        status, body = self.call("POST", f"/v1/actions/{aid}/execute", "approver.amit", None, {"idempotency-key": "hold-amit-exec"})
        self.assertEqual(status, 200)
        self.assertIn(body["status"], ("executed", "verified"))

    def test_requester_cannot_approve_own_action(self):
        _, action = self.call("POST", "/v1/actions", "approver.amit", self.propose_body("self-appr-01"),
                              {"idempotency-key": "self-appr-01"})
        status, body = self.call("POST", f"/v1/actions/{action['action_id']}/approve", "approver.amit", None, {"idempotency-key": "self-appr-try"})
        self.assertEqual(status, 403)
        self.assertIn("own action", body["error"])

    def test_reject_requires_a_reason(self):
        _, action = self.call("POST", "/v1/actions", "analyst.ravi", self.propose_body("reject-0001"),
                              {"idempotency-key": "reject-0001"})
        status, _ = self.call("POST", f"/v1/actions/{action['action_id']}/reject", "approver.amit", {"reason": "no"}, {"idempotency-key": "reject-no-reason"})
        self.assertEqual(status, 422)

    def test_chat_hold_is_routed_through_approval_and_not_executed(self):
        target = self.fresh_merchant()
        status, body = self.call("POST", "/v1/chat", "analyst.ravi",
                                 {"message": f"Place a payout hold on {target}"},
                                 {"idempotency-key": "chat-hold-0001"})
        self.assertEqual((status, body["intent"], body["tool"]), (200, "payout_hold", "propose_action"))
        self.assertEqual(body["data"]["status"], "proposed")
        _, again = self.call("POST", "/v1/chat", "analyst.ravi",
                             {"message": f"Place a payout hold on {target}"},
                             {"idempotency-key": "chat-hold-0001"})
        self.assertEqual(again["data"]["action_id"], body["data"]["action_id"])


class ChatAndMemory(ApiCase):
    def test_draft_and_deadline_questions_are_routed(self):
        _, body = self.call("POST", "/v1/chat", "analyst.ravi",
                            {"message": f"Assemble evidence and draft a representment for {self.own_dispute}"})
        self.assertEqual((body["intent"], body["tool"]), ("draft", "draft_dispute"))
        _, body = self.call("POST", "/v1/chat", "analyst.ravi",
                            {"message": "Which open disputes will miss their deadline in the next 48 hours?"})
        self.assertEqual(body["intent"], "deadlines")
        self.assertIn("overdue or due", body["reply"])

    def test_out_of_scope_question_abstains(self):
        _, body = self.call("POST", "/v1/chat", "analyst.ravi", {"message": "what is the weather on mars"})
        self.assertIn("don't have evidence", body["reply"])

    def test_merchant_risk_is_reported_as_not_built(self):
        _, body = self.call("POST", "/v1/chat", "analyst.ravi",
                            {"message": "Why did merchant M-20431's refund rate triple this week?"})
        self.assertEqual(body["intent"], "merchant_risk")
        self.assertIn("not built", body["reply"])

    def test_case_memory_is_scoped_to_case_and_principal(self):
        self.call("POST", "/v1/chat", "analyst.ravi", {"message": "Which disputes are due soon?", "case_id": self.case_a})
        self.call("POST", "/v1/chat", "analyst.ravi", {"message": "what is the weather on mars", "case_id": self.case_a})
        status, mine = self.call("GET", f"/v1/memory?case_id={self.case_a}", "analyst.ravi")
        self.assertEqual(status, 200)
        self.assertEqual(len(mine["turns"]), 2)
        self.assertEqual(self.call("GET", f"/v1/memory?case_id={self.case_a}", "analyst.jo")[1]["turns"], [])
        self.assertEqual(self.call("GET", f"/v1/memory?case_id={self.case_b}", "analyst.ravi")[1]["turns"], [])
        _, history = self.call("POST", "/v1/chat", "analyst.ravi", {"message": "what did we check so far",
                                                                   "case_id": self.case_a})
        self.assertIn("2 earlier copilot turn", history["reply"])

    def test_memory_stores_no_message_text(self):
        self.call("POST", "/v1/chat", "analyst.ravi", {"message": "Which disputes are due soon?", "case_id": self.case_a})
        columns = [r[0] for r in self.audit("PRAGMA table_info(copilot_memory)")]
        self.assertNotIn("message", columns)
        self.assertNotIn("text", columns)

    def test_case_detail_graph_holds_no_card_or_device_fields(self):
        _, graph = self.call("GET", f"/v1/cases/{self.case_a}", "analyst.ravi")
        self.assertGreater(len(graph["members"]), 1)
        node_ids = {n["id"] for n in graph["nodes"]}
        for node in graph["nodes"]:
            self.assertFalse({"card_token", "bin", "last4", "customer_id", "device_id", "ip"} & set(node))
        for edge in graph["edges"]:
            self.assertIn(edge["source"], node_ids)
            self.assertIn(edge["target"], node_ids)


class Validation(ApiCase):
    def test_bad_inputs_are_rejected_with_fixed_messages(self):
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", {"message": ""})[0], 422)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", {"message": "hi there", "extra": 1})[0], 422)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", {"message": "hi", "case_id": "CASE-x"})[0], 422)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", raw=b"{not json")[0], 400)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", raw=b"[1,2]",
                                   headers={"content-type": "application/json"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", raw=b"{}",
                                   headers={"content-type": "text/plain"})[0], 415)
        self.assertEqual(self.call("GET", "/v1/queue?window_hours=abc", "analyst.ravi")[0], 422)
        self.assertEqual(self.call("GET", "/v1/queue?window_hours=-1", "analyst.ravi")[0], 422)
        self.assertEqual(self.call("POST", "/v1/chat", "analyst.ravi", raw=b"{" + b"x" * 17000)[0], 413)

    def test_console_files_are_served_with_security_headers_from_transport(self):
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        for control in ("lookup-form", "proposal-dialog", "decision-dialog", "case-memory", "action-detail-dialog"):
            self.assertIn(f'id="{control}"', page)
        status, script = self.call("GET", "/static/console.js")
        self.assertEqual(status, 200)
        for workflow in ("lookupRecord", "submitProposal", "submitDecision", "showActionDetail", "loadCaseMemory"):
            self.assertIn(workflow, script)
        status, stylesheet = self.call("GET", "/static/console.css")
        self.assertEqual(status, 200)
        self.assertIn(".app-dialog", stylesheet)
        self.assertIn(".lookup-form", stylesheet)
        self.assertEqual(self.call("GET", "/static/../../secrets")[0], 404)


class Transport(unittest.TestCase):
    def test_real_socket_serves_console_and_limits_body(self):
        db = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
        shutil.copy(DATABASE_PATH, db)
        server = make_server(db, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            response.read()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.putrequest("POST", "/v1/chat")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "20000")
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 413)
        finally:
            server.shutdown()
            server.server_close()

    def test_server_binds_to_loopback_only(self):
        db = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
        shutil.copy(DATABASE_PATH, db)
        with self.assertRaises(ValueError):
            make_server(db, "0.0.0.0", 0)


if __name__ == "__main__":
    unittest.main()
