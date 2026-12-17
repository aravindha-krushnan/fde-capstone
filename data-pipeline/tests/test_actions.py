"""Tests for the privileged-action workflow (approval plan, Rules and Storage).

Every test runs on a fresh copy of the seed database, so the real database is not changed.
Actors are declared in the tests, as they are on the command line in this prototype.
"""

import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from data_pipeline import cli
from data_pipeline.actions import simulator, workflow
from data_pipeline.actions.models import ActorIn, ProposalIn
from data_pipeline.actions.policy import approver_roles, is_high_impact, required_approvals
from data_pipeline.build import DATABASE_PATH

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_copy import seed_copy  # noqa: E402

ANALYST = ActorIn(id="analyst.ravi", role="analyst")
APPROVER_1 = ActorIn(id="approver.one", role="approver")
APPROVER_2 = ActorIn(id="approver.two", role="approver")
SENIOR_1 = ActorIn(id="senior.one", role="senior_approver")
SENIOR_2 = ActorIn(id="senior.two", role="senior_approver")
SUPPORT = ActorIn(id="support.meena", role="support_agent")
GOOD_TEXT = "Merchant refund rate tripled; hold payouts while the review runs."
IMPACT = "Merchant payouts paused until review; no customer impact."
ROLLBACK = "Release the payout hold on the merchant record."


def _copy_database() -> Path:
    temp = Path(tempfile.mkdtemp())
    return seed_copy(temp)


def _merchant() -> str:
    connection = sqlite3.connect(DATABASE_PATH)
    try:
        return connection.execute(
            "SELECT merchant_id FROM transactions GROUP BY merchant_id ORDER BY COUNT(*) DESC LIMIT 1"
        ).fetchone()[0]
    finally:
        connection.close()


def _transaction_in_range(low: Decimal, high: Decimal | None) -> tuple[str, str, str]:
    connection = sqlite3.connect(DATABASE_PATH)
    try:
        query = ("SELECT txn_id, amount, currency FROM transactions "
                 "WHERE txn_id LIKE 'TXN-%' AND CAST(amount AS REAL) >= ?")
        params: list[object] = [float(low)]
        if high is not None:
            query += " AND CAST(amount AS REAL) < ?"
            params.append(float(high))
        return connection.execute(query + " ORDER BY txn_id LIMIT 1", params).fetchone()
    finally:
        connection.close()



def _hold_proposal(key: str = "hold-key-0001", merchant: str | None = None) -> ProposalIn:
    return ProposalIn(
        action_type="payout_hold",
        target=merchant or _merchant(),
        reason=GOOD_TEXT,
        expected_impact=IMPACT,
        rollback_plan=ROLLBACK,
        idempotency_key=key,
    )


def _refund_proposal(txn_id: str, amount: str, currency: str, key: str) -> ProposalIn:
    return ProposalIn(
        action_type="refund",
        target=txn_id,
        amount=Decimal(amount),
        currency=currency,
        reason="Customer was charged twice; refund one duplicate charge.",
        expected_impact="Customer receives one refund.",
        rollback_plan="Reverse the simulated refund record.",
        idempotency_key=key,
    )


class WorkflowTestCase(unittest.TestCase):
    def setUp(self):
        self.db = _copy_database()

    def count(self, sql: str, params=()) -> int:
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchone()[0]
        finally:
            connection.close()

    def events(self, action_id: str | None = None) -> list[tuple[str, str]]:
        connection = sqlite3.connect(self.db)
        try:
            if action_id is None:
                rows = connection.execute("SELECT event_type, outcome FROM action_events ORDER BY event_id")
            else:
                rows = connection.execute(
                    "SELECT event_type, outcome FROM action_events WHERE action_id = ? ORDER BY event_id",
                    (action_id,),
                )
            return [tuple(row) for row in rows]
        finally:
            connection.close()


def simulator_state(db: Path, merchant: str) -> bool:
    connection = sqlite3.connect(db)
    try:
        row = connection.execute(
            "SELECT payout_hold FROM sim_merchant_controls WHERE merchant_id = ?", (merchant,)
        ).fetchone()
        return row is not None and row[0] == 1
    finally:
        connection.close()


class PolicyTests(unittest.TestCase):
    def test_payout_hold_is_always_high_impact_with_two_approvers(self):
        self.assertTrue(is_high_impact("payout_hold", None))
        self.assertEqual(required_approvals("payout_hold", None), 2)
        self.assertEqual(approver_roles("payout_hold", None), ("approver", "senior_approver"))

    def test_refund_threshold_sets_tier_and_approver_role(self):
        self.assertEqual(required_approvals("refund", Decimal("4999.99")), 1)
        self.assertEqual(approver_roles("refund", Decimal("4999.99")), ("approver", "senior_approver"))
        self.assertEqual(required_approvals("refund", Decimal("5000.00")), 2)
        self.assertEqual(approver_roles("refund", Decimal("5000.00")), ("senior_approver",))


class ProposalValidationTests(unittest.TestCase):
    def test_pan_in_reason_is_refused_without_echo(self):
        with self.assertRaises(ValidationError) as caught:
            ProposalIn(
                action_type="payout_hold",
                target="M-20069",
                reason="Card 4111 1111 1111 1111 used on many merchants.",
                expected_impact=IMPACT,
                rollback_plan=ROLLBACK,
                idempotency_key="hold-key-leak",
            )
        message = str(caught.exception)
        self.assertIn("card_number", message)
        self.assertNotIn("4111", message)

    def test_refund_needs_amount_and_currency(self):
        with self.assertRaises(ValidationError):
            ProposalIn(
                action_type="refund", target="TXN-0001", reason=GOOD_TEXT, expected_impact=IMPACT,
                rollback_plan=ROLLBACK, idempotency_key="refund-no-amount",
            )

    def test_payout_hold_needs_merchant_target(self):
        with self.assertRaises(ValidationError):
            ProposalIn(
                action_type="payout_hold", target="TXN-0001", reason=GOOD_TEXT, expected_impact=IMPACT,
                rollback_plan=ROLLBACK, idempotency_key="hold-wrong-target",
            )


class PayoutHoldTests(WorkflowTestCase):
    def test_full_path_requires_two_approvers_then_executes_verifies_and_reverses(self):
        merchant = _merchant()
        proposed = workflow.propose(self.db, APPROVER_1, _hold_proposal(merchant=merchant))
        action_id = proposed["action_id"]
        self.assertEqual(proposed["status"], "proposed")
        self.assertEqual(proposed["required_approvals"], 2)

        after_first = workflow.approve(self.db, APPROVER_2, action_id)
        self.assertEqual(after_first["status"], "proposed")
        self.assertEqual(len(after_first["approvals"]), 1)

        approved = workflow.approve(self.db, SENIOR_1, action_id)
        self.assertEqual(approved["status"], "approved")

        executed = workflow.execute(self.db, ANALYST, action_id)
        self.assertEqual(executed["status"], "verified")
        self.assertIn("matches", executed["verification"])
        self.assertTrue(simulator_state(self.db, merchant))

        reversed_action = workflow.reverse(self.db, SENIOR_2, action_id, "Review closed; no fraud found.")
        self.assertEqual(reversed_action["status"], "reversed")
        self.assertFalse(simulator_state(self.db, merchant))

        event_types = [event for event, _ in self.events(action_id)]
        self.assertEqual(
            event_types,
            ["proposed", "approved", "approved", "executed", "verified", "reversed"],
        )

    def test_requester_cannot_approve_own_action(self):
        proposed = workflow.propose(self.db, APPROVER_1, _hold_proposal())
        with self.assertRaises(workflow.AuthorizationError) as caught:
            workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        self.assertIn("own action", str(caught.exception))
        self.assertIn(("approve_refused", "refused"), self.events(proposed["action_id"]))

    def test_same_approver_cannot_approve_twice(self):
        proposed = workflow.propose(self.db, ANALYST, _hold_proposal())
        workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        self.assertIn("already decided", str(caught.exception))
        self.assertEqual(workflow.show(self.db, proposed["action_id"])["status"], "proposed")

    def test_analyst_cannot_approve_and_attempt_is_audited(self):
        proposed = workflow.propose(self.db, ANALYST, _hold_proposal())
        with self.assertRaises(workflow.AuthorizationError):
            workflow.approve(self.db, ANALYST, proposed["action_id"])
        self.assertEqual(workflow.show(self.db, proposed["action_id"])["status"], "proposed")
        self.assertIn(("approve_refused", "refused"), self.events(proposed["action_id"]))

    def test_support_agent_cannot_propose(self):
        with self.assertRaises(workflow.AuthorizationError):
            workflow.propose(self.db, SUPPORT, _hold_proposal(key="support-key-01"))
        self.assertEqual(self.count("SELECT COUNT(*) FROM privileged_actions"), 0)
        self.assertEqual(self.events()[-1], ("propose_refused", "refused"))

    def test_unapproved_action_cannot_execute(self):
        merchant = _merchant()
        proposed = workflow.propose(self.db, ANALYST, _hold_proposal(merchant=merchant))
        with self.assertRaises(workflow.WorkflowError):
            workflow.execute(self.db, ANALYST, proposed["action_id"])
        self.assertFalse(simulator_state(self.db, merchant))

    def test_second_execute_is_refused_and_does_not_repeat_the_effect(self):
        merchant = _merchant()
        proposed = workflow.propose(self.db, ANALYST, _hold_proposal(merchant=merchant))
        workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        workflow.approve(self.db, APPROVER_2, proposed["action_id"])
        workflow.execute(self.db, ANALYST, proposed["action_id"])
        with self.assertRaises(workflow.WorkflowError):
            workflow.execute(self.db, ANALYST, proposed["action_id"])
        self.assertEqual(self.count("SELECT COUNT(*) FROM sim_merchant_controls WHERE payout_hold = 1"), 1)

    def test_rejected_action_cannot_be_approved(self):
        proposed = workflow.propose(self.db, ANALYST, _hold_proposal())
        rejected = workflow.reject(self.db, APPROVER_1, proposed["action_id"], "Insufficient evidence attached.")
        self.assertEqual(rejected["status"], "rejected")
        with self.assertRaises(workflow.WorkflowError):
            workflow.approve(self.db, APPROVER_2, proposed["action_id"])

    def test_second_hold_on_same_merchant_is_refused(self):
        merchant = _merchant()
        first = workflow.propose(self.db, ANALYST, _hold_proposal(key="hold-key-first", merchant=merchant))
        workflow.approve(self.db, APPROVER_1, first["action_id"])
        workflow.approve(self.db, APPROVER_2, first["action_id"])
        workflow.execute(self.db, ANALYST, first["action_id"])
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.propose(self.db, ANALYST, _hold_proposal(key="hold-key-second", merchant=merchant))
        self.assertIn("already on payout hold", str(caught.exception))

    def test_unknown_merchant_is_refused_and_audited(self):
        with self.assertRaises(workflow.WorkflowError):
            workflow.propose(self.db, ANALYST, _hold_proposal(key="hold-unknown", merchant="M-999999999"))
        self.assertEqual(self.count("SELECT COUNT(*) FROM privileged_actions"), 0)
        self.assertEqual(self.events()[-1], ("propose_refused", "refused"))


class RefundTests(WorkflowTestCase):
    def test_low_refund_needs_one_approver(self):
        txn_id, amount, currency = _transaction_in_range(Decimal("100"), Decimal("4999"))
        proposed = workflow.propose(
            self.db, ANALYST, _refund_proposal(txn_id, "50.00", currency, "refund-low-0001")
        )
        self.assertEqual(proposed["required_approvals"], 1)
        approved = workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        self.assertEqual(approved["status"], "approved")
        executed = workflow.execute(self.db, ANALYST, proposed["action_id"])
        self.assertEqual(executed["status"], "verified")

    def test_high_refund_needs_senior_approvers_only(self):
        txn_id, amount, currency = _transaction_in_range(Decimal("5000"), None)
        proposed = workflow.propose(
            self.db, ANALYST, _refund_proposal(txn_id, "5000.00", currency, "refund-high-0001")
        )
        self.assertEqual(proposed["required_approvals"], 2)
        with self.assertRaises(workflow.AuthorizationError):
            workflow.approve(self.db, APPROVER_1, proposed["action_id"])
        after_one = workflow.approve(self.db, SENIOR_1, proposed["action_id"])
        self.assertEqual(after_one["status"], "proposed")
        approved = workflow.approve(self.db, SENIOR_2, proposed["action_id"])
        self.assertEqual(approved["status"], "approved")

    def test_refund_above_transaction_amount_is_refused(self):
        txn_id, amount, currency = _transaction_in_range(Decimal("100"), Decimal("4999"))
        too_much = str(Decimal(amount) + Decimal("1.00"))
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.propose(self.db, ANALYST, _refund_proposal(txn_id, too_much, currency, "refund-over-0001"))
        self.assertIn("refundable", str(caught.exception))
        self.assertEqual(self.count("SELECT COUNT(*) FROM privileged_actions"), 0)

    def test_second_refund_cannot_double_refund_the_same_transaction(self):
        txn_id, amount, currency = _transaction_in_range(Decimal("100"), Decimal("4999"))
        first = workflow.propose(self.db, ANALYST, _refund_proposal(txn_id, amount, currency, "refund-full-0001"))
        workflow.approve(self.db, APPROVER_1, first["action_id"])
        workflow.execute(self.db, ANALYST, first["action_id"])
        with self.assertRaises(workflow.WorkflowError):
            workflow.propose(self.db, ANALYST, _refund_proposal(txn_id, "1.00", currency, "refund-dup-0002"))

    def test_currency_mismatch_is_refused(self):
        txn_id, amount, currency = _transaction_in_range(Decimal("100"), Decimal("4999"))
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.propose(self.db, ANALYST, _refund_proposal(txn_id, "10.00", "USD", "refund-curr-0001"))
        self.assertIn("currency", str(caught.exception))


class IdempotencyAndAuditTests(WorkflowTestCase):
    def test_same_key_and_proposal_returns_existing_action(self):
        first = workflow.propose(self.db, ANALYST, _hold_proposal(key="idem-key-0001"))
        again = workflow.propose(self.db, ANALYST, _hold_proposal(key="idem-key-0001"))
        self.assertEqual(again["action_id"], first["action_id"])
        self.assertTrue(again["replayed"])
        self.assertEqual(self.count("SELECT COUNT(*) FROM privileged_actions"), 1)

    def test_same_key_with_different_proposal_is_refused(self):
        workflow.propose(self.db, ANALYST, _hold_proposal(key="idem-key-0002"))
        changed = ProposalIn(
            action_type="payout_hold",
            target=_merchant(),
            reason="A different justification for the same key.",
            expected_impact=IMPACT,
            rollback_plan=ROLLBACK,
            idempotency_key="idem-key-0002",
        )
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.propose(self.db, ANALYST, changed)
        self.assertIn("different proposal", str(caught.exception))

    def test_leak_refusal_is_audited_with_kind_only(self):
        try:
            ProposalIn(
                action_type="payout_hold",
                target=_merchant(),
                reason="Customer card 4111 1111 1111 1111 keeps failing.",
                expected_impact=IMPACT,
                rollback_plan=ROLLBACK,
                idempotency_key="leak-key-0001",
            )
        except ValidationError as error:
            workflow.record_validation_refusal(self.db, ANALYST, str(error))
        self.assertEqual(self.events()[-1], ("propose_refused", "refused"))
        connection = sqlite3.connect(self.db)
        try:
            detail = connection.execute("SELECT detail FROM action_events ORDER BY event_id DESC LIMIT 1").fetchone()[0]
        finally:
            connection.close()
        self.assertIn("card_number", detail)
        self.assertNotIn("4111", detail)

    def test_audit_log_refuses_update_and_delete(self):
        workflow.propose(self.db, ANALYST, _hold_proposal(key="audit-key-0001"))
        connection = sqlite3.connect(self.db)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE action_events SET outcome = 'ok'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM action_events")
        finally:
            connection.close()

    def test_unknown_action_attempt_is_audited(self):
        with self.assertRaises(workflow.WorkflowError):
            workflow.approve(self.db, APPROVER_1, "00000000-0000-4000-8000-000000000000")
        self.assertEqual(self.events()[-1], ("approve_refused", "refused"))

    def test_case_link_must_exist(self):
        with self.assertRaises(workflow.WorkflowError) as caught:
            workflow.propose(
                self.db, ANALYST,
                ProposalIn(
                    action_type="payout_hold", target=_merchant(), reason=GOOD_TEXT, expected_impact=IMPACT,
                    rollback_plan=ROLLBACK, idempotency_key="case-key-0001", case_id="CASE-DOES-NOT-EXIST",
                ),
            )
        self.assertIn("unknown case", str(caught.exception))


class CommandLineTests(WorkflowTestCase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(["action", "--db", str(self.db), *args])
        return code, buffer.getvalue()

    def test_propose_approve_execute_show_through_cli(self):
        merchant = _merchant()
        code, out = self.run_cli(
            "propose", "--type", "payout_hold", "--target", merchant,
            "--reason", GOOD_TEXT, "--impact", IMPACT, "--rollback", ROLLBACK,
            "--key", "cli-key-0001", "--actor", "analyst.ravi", "--role", "analyst",
        )
        self.assertEqual(code, 0, out)
        action_id = out.split()[0]
        self.assertEqual(self.run_cli("approve", action_id, "--actor", "approver.one", "--role", "approver")[0], 0)
        self.assertEqual(self.run_cli("approve", action_id, "--actor", "senior.one", "--role", "senior_approver")[0], 0)
        self.assertEqual(self.run_cli("execute", action_id, "--actor", "analyst.ravi", "--role", "analyst")[0], 0)
        code, out = self.run_cli("show", action_id)
        self.assertEqual(code, 0)
        self.assertIn("status verified", out)

    def test_cli_denial_returns_exit_code_3(self):
        code, out = self.run_cli(
            "propose", "--type", "payout_hold", "--target", _merchant(),
            "--reason", GOOD_TEXT, "--impact", IMPACT, "--rollback", ROLLBACK,
            "--key", "cli-key-0002", "--actor", "analyst.ravi", "--role", "analyst",
        )
        action_id = out.split()[0]
        code, out = self.run_cli("approve", action_id, "--actor", "analyst.ravi", "--role", "analyst")
        self.assertEqual(code, 3)
        self.assertIn("DENIED", out)

    def test_cli_leak_is_refused_and_does_not_echo_the_value(self):
        code, out = self.run_cli(
            "propose", "--type", "payout_hold", "--target", _merchant(),
            "--reason", "Card 4111 1111 1111 1111 used twice.", "--impact", IMPACT, "--rollback", ROLLBACK,
            "--key", "cli-key-0003", "--actor", "analyst.ravi", "--role", "analyst",
        )
        self.assertEqual(code, 2)
        self.assertIn("card_number", out)
        self.assertNotIn("4111", out)
        self.assertEqual(self.count("SELECT COUNT(*) FROM privileged_actions"), 0)
        self.assertEqual(self.events()[-1], ("propose_refused", "refused"))


if __name__ == "__main__":
    unittest.main()
