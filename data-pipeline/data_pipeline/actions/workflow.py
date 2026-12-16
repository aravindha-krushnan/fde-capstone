"""Privileged-action workflow: propose, approve, reject, execute, verify, reverse, audit.

State machine (brief: proposed | approved | rejected | executed | verified | reversed):

    proposed --approve (all required approvers)--> approved --execute--> executed --verify--> verified
    proposed --reject--> rejected
    executed or verified --reverse--> reversed

Rules that every operation follows:
- Each operation runs in one transaction (BEGIN IMMEDIATE). It commits on success.
- A refusal (WorkflowError, AuthorizationError) is raised only before any state change. The refusal
  is written to the audit log and committed, and then the error is raised. An unauthorised attempt
  is therefore always visible in the audit log.
- Any other exception rolls the transaction back, so a half-done execution never stays in the
  simulator.
- The audit log (action_events) is append-only: triggers refuse UPDATE and DELETE.
- Audit detail holds identifiers, action types, counts and reason codes only. Never card, account,
  or personal values.
"""

import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from ..correlation.store import ensure_cases_tables
from ..drafting.store import ensure_drafts_table
from . import simulator
from .models import ActorIn, ProposalIn, check_free_text, is_action_id
from .policy import ROLES, approver_roles, required_approvals

audit_log = logging.getLogger("data_pipeline.actions.audit")

ACTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS privileged_actions (
    action_id TEXT PRIMARY KEY,
    action_type TEXT NOT NULL CHECK (action_type IN ('payout_hold', 'refund', 'representment')),
    target TEXT NOT NULL,
    amount TEXT,
    currency TEXT,
    reason TEXT NOT NULL,
    expected_impact TEXT NOT NULL,
    rollback_plan TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    case_id TEXT,
    draft_id TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    proposal_hash TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    requested_role TEXT NOT NULL,
    required_approvals INTEGER NOT NULL CHECK (required_approvals IN (1, 2)),
    impact_summary TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected', 'executed', 'verified', 'reversed')),
    rejection_reason TEXT,
    reversal_reason TEXT,
    verification TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    executed_at TEXT,
    verified_at TEXT,
    reversed_at TEXT
);

CREATE TABLE IF NOT EXISTS action_approvals (
    action_id TEXT NOT NULL REFERENCES privileged_actions(action_id),
    approver_id TEXT NOT NULL,
    approver_role TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    decided_at TEXT NOT NULL,
    PRIMARY KEY (action_id, approver_id)
);

CREATE TABLE IF NOT EXISTS action_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id TEXT,
    event_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'refused', 'failed')),
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS action_events_no_update BEFORE UPDATE ON action_events
BEGIN
    SELECT RAISE(ABORT, 'audit log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS action_events_no_delete BEFORE DELETE ON action_events
BEGIN
    SELECT RAISE(ABORT, 'audit log is append-only');
END;

CREATE INDEX IF NOT EXISTS idx_action_events_action ON action_events(action_id);
"""


class WorkflowError(Exception):
    """Refused. Nothing changed; the refusal is in the audit log."""


class AuthorizationError(WorkflowError):
    """Refused because the actor's role or identity does not allow the operation."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _transaction(database_path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(database_path, isolation_level=None, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        connection.executescript(ACTION_SCHEMA)
        ensure_cases_tables(connection)
        simulator.ensure_simulator_tables(connection)
        ensure_drafts_table(connection)
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except WorkflowError:
            connection.execute("COMMIT")  # refusals only happen before any state change
            raise
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")
    finally:
        connection.close()


def _write_event(
    connection: sqlite3.Connection,
    action_id: str | None,
    event_type: str,
    actor: ActorIn,
    outcome: str,
    detail: dict,
) -> None:
    connection.execute(
        """
        INSERT INTO action_events (action_id, event_type, actor_id, actor_role, outcome, detail, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (action_id, event_type, actor.id, actor.role, outcome, json.dumps(detail, sort_keys=True), _now()),
    )


def _refuse(
    connection: sqlite3.Connection,
    action_id: str | None,
    operation: str,
    actor: ActorIn,
    reason: str,
    error: type[WorkflowError] = WorkflowError,
    detail: dict | None = None,
) -> None:
    payload = {"reason": reason, **(detail or {})}
    _write_event(connection, action_id, f"{operation}_refused", actor, "refused", payload)
    audit_log.warning("privileged action %s refused: role=%s reason=%s", operation, actor.role, reason)
    raise error(reason)


def _load(connection: sqlite3.Connection, action_id: str) -> sqlite3.Row | None:
    return connection.execute("SELECT * FROM privileged_actions WHERE action_id = ?", (action_id,)).fetchone()


def _amount(row: sqlite3.Row) -> Decimal | None:
    return None if row["amount"] is None else Decimal(row["amount"])


def _case_exists(connection: sqlite3.Connection, case_id: str) -> bool:
    return connection.execute("SELECT 1 FROM cases WHERE case_id = ?", (case_id,)).fetchone() is not None


def _view(connection: sqlite3.Connection, action_id: str) -> dict:
    row = _load(connection, action_id)
    result = {key: row[key] for key in row.keys() if key != "proposal_hash"}
    result["amount"] = row["amount"]
    result["evidence_refs"] = json.loads(row["evidence_refs"])
    result["impact_summary"] = json.loads(row["impact_summary"])
    result["approvals"] = [
        dict(entry)
        for entry in connection.execute(
            """
            SELECT approver_id, approver_role, decision, decided_at FROM action_approvals
            WHERE action_id = ? ORDER BY decided_at, approver_id
            """,
            (action_id,),
        )
    ]
    events = []
    for entry in connection.execute(
        """
        SELECT event_id, event_type, actor_id, actor_role, outcome, detail, created_at
        FROM action_events WHERE action_id = ? ORDER BY event_id
        """,
        (action_id,),
    ):
        event = dict(entry)
        event["detail"] = json.loads(event["detail"])
        events.append(event)
    result["events"] = events
    return result


def _decision_recorded(connection: sqlite3.Connection, action_id: str, approver_id: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM action_approvals WHERE action_id = ? AND approver_id = ?", (action_id, approver_id)
        ).fetchone()
        is not None
    )


def _refundable_remaining(connection: sqlite3.Connection, txn_id: str) -> tuple[Decimal, str, str] | None:
    """Remaining refundable amount, transaction currency and transaction amount; None if unknown."""
    txn = connection.execute(
        "SELECT amount, currency FROM transactions WHERE txn_id = ?", (txn_id,)
    ).fetchone()
    if txn is None:
        return None
    remaining = Decimal(txn["amount"]) - simulator.issued_refunds_total(connection, txn_id)
    return remaining, txn["currency"], txn["amount"]


def _simulator_matches(connection: sqlite3.Connection, row: sqlite3.Row, *, reversed_state: bool) -> bool:
    """Read the simulator back and compare it with the action. Used after execute and reverse."""
    if row["action_type"] == "payout_hold":
        held = connection.execute(
            "SELECT payout_hold, action_id FROM sim_merchant_controls WHERE merchant_id = ?", (row["target"],)
        ).fetchone()
        if reversed_state:
            return held is None or held["payout_hold"] == 0
        return held is not None and held["payout_hold"] == 1 and held["action_id"] == row["action_id"]
    if row["action_type"] == "representment":
        submitted = simulator.representment_state(connection, row["action_id"])
        if submitted is None:
            return False
        status, draft_id = submitted
        expected = "withdrawn" if reversed_state else "submitted"
        return status == expected and draft_id == row["draft_id"]
    state = simulator.refund_state(connection, row["action_id"])
    if state is None:
        return False
    status, amount = state
    expected_status = "reversed" if reversed_state else "issued"
    return status == expected_status and amount == Decimal(row["amount"])


def _check_representment(connection: sqlite3.Connection, actor: ActorIn, proposal: ProposalIn):
    """Refusal checks for a representment. Returns (amount, currency, impact) for storage."""
    dispute = connection.execute(
        """
        SELECT disp.status, t.amount, t.currency FROM disputes disp
        JOIN transactions t ON t.txn_id = disp.txn_id WHERE disp.dispute_id = ?
        """,
        (proposal.target,),
    ).fetchone()
    if dispute is None:
        _refuse(connection, None, "propose", actor, "unknown target dispute")
    if dispute["status"] != "open":
        _refuse(connection, None, "propose", actor, "dispute is not open")
    draft = connection.execute(
        "SELECT dispute_id, status FROM dispute_drafts WHERE draft_id = ?", (proposal.draft_id,)
    ).fetchone()
    if draft is None:
        _refuse(connection, None, "propose", actor, "unknown draft")
    if draft["dispute_id"] != proposal.target:
        _refuse(connection, None, "propose", actor, "draft belongs to another dispute")
    if draft["status"] != "drafted":
        _refuse(connection, None, "propose", actor, "draft is not a complete letter")
    active = connection.execute(
        """
        SELECT 1 FROM privileged_actions
        WHERE action_type = 'representment' AND target = ? AND status NOT IN ('rejected', 'reversed')
        """,
        (proposal.target,),
    ).fetchone()
    if active is not None:
        _refuse(connection, None, "propose", actor, "dispute already has an active representment")
    return Decimal(dispute["amount"]), dispute["currency"], {"disputed_amount": dispute["amount"]}


def propose(database_path: Path, actor: ActorIn, proposal: ProposalIn) -> dict:
    with _transaction(database_path) as connection:
        if actor.role not in ROLES:
            _refuse(connection, None, "propose", actor, "role may not request actions", AuthorizationError)

        existing = connection.execute(
            "SELECT action_id, proposal_hash FROM privileged_actions WHERE idempotency_key = ?",
            (proposal.idempotency_key,),
        ).fetchone()
        if existing is not None:
            if existing["proposal_hash"] != proposal.proposal_hash():
                _refuse(
                    connection, None, "propose", actor,
                    "idempotency key was already used for a different proposal",
                )
            result = _view(connection, existing["action_id"])
            result["replayed"] = True
            return result

        if proposal.case_id is not None and not _case_exists(connection, proposal.case_id):
            _refuse(connection, None, "propose", actor, "unknown case")

        if proposal.action_type == "payout_hold":
            merchant_txns = connection.execute(
                "SELECT COUNT(*) FROM transactions WHERE merchant_id = ?", (proposal.target,)
            ).fetchone()[0]
            if merchant_txns == 0:
                _refuse(connection, None, "propose", actor, "unknown target merchant")
            if simulator.merchant_on_hold(connection, proposal.target):
                _refuse(connection, None, "propose", actor, "merchant is already on payout hold")
            impact = {"merchant_transactions": merchant_txns}
            stored_amount, stored_currency = proposal.amount, proposal.currency
        elif proposal.action_type == "refund":
            found = _refundable_remaining(connection, proposal.target)
            if found is None:
                _refuse(connection, None, "propose", actor, "unknown target transaction")
            remaining, currency, _ = found
            if proposal.currency != currency:
                _refuse(connection, None, "propose", actor, "currency does not match the transaction")
            if proposal.amount > remaining:
                _refuse(connection, None, "propose", actor, "refund exceeds the refundable amount")
            impact = {"refundable_remaining": str(remaining)}
            stored_amount, stored_currency = proposal.amount, proposal.currency
        else:
            stored_amount, stored_currency, impact = _check_representment(connection, actor, proposal)

        required = required_approvals(proposal.action_type, stored_amount)
        action_id = str(uuid.uuid4())
        now = _now()
        connection.execute(
            """
            INSERT INTO privileged_actions (
                action_id, action_type, target, amount, currency, reason, expected_impact, rollback_plan,
                evidence_refs, case_id, draft_id, idempotency_key, proposal_hash, requested_by, requested_role,
                required_approvals, impact_summary, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?)
            """,
            (
                action_id, proposal.action_type, proposal.target,
                None if stored_amount is None else str(stored_amount), stored_currency,
                proposal.reason, proposal.expected_impact, proposal.rollback_plan,
                json.dumps(proposal.evidence_refs), proposal.case_id, proposal.draft_id,
                proposal.idempotency_key,
                proposal.proposal_hash(), actor.id, actor.role, required,
                json.dumps(impact, sort_keys=True), now, now,
            ),
        )
        _write_event(
            connection, action_id, "proposed", actor, "ok",
            {"action_type": proposal.action_type, "target": proposal.target, "required_approvals": required},
        )
        return _view(connection, action_id)


def record_validation_refusal(database_path: Path, actor: ActorIn, message: str) -> None:
    """Audit a proposal that failed validation (for example, a leak-gate finding).

    The message must name rules and kinds of value only. It is stored as given, so callers pass
    the validation message, never the input.
    """
    try:
        with _transaction(database_path) as connection:
            _refuse(connection, None, "propose", actor, f"proposal failed validation: {message}")
    except WorkflowError:
        pass  # the refusal is committed; the caller reports it


def _decide(database_path: Path, actor: ActorIn, action_id: str, decision: str, reason: str | None) -> dict:
    """Shared path for approve and reject: role, state, self-decision and duplicate checks."""
    operation = "approve" if decision == "approved" else "reject"
    with _transaction(database_path) as connection:
        if not is_action_id(action_id):
            _refuse(connection, action_id, operation, actor, "unknown action")
        row = _load(connection, action_id)
        if row is None:
            _refuse(connection, action_id, operation, actor, "unknown action")
        allowed = approver_roles(row["action_type"], _amount(row))
        if actor.role not in allowed:
            _refuse(
                connection, action_id, operation, actor,
                "role may not decide on this action type or amount", AuthorizationError,
            )
        if row["status"] != "proposed":
            _refuse(connection, action_id, operation, actor, f"action is {row['status']}, not awaiting a decision")
        if actor.id == row["requested_by"]:
            _refuse(
                connection, action_id, operation, actor,
                "requester cannot decide on their own action", AuthorizationError,
            )
        if _decision_recorded(connection, action_id, actor.id):
            _refuse(connection, action_id, operation, actor, "this approver has already decided")

        now = _now()
        connection.execute(
            """
            INSERT INTO action_approvals (action_id, approver_id, approver_role, decision, decided_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (action_id, actor.id, actor.role, decision, now),
        )
        if decision == "rejected":
            connection.execute(
                "UPDATE privileged_actions SET status = 'rejected', rejection_reason = ?, updated_at = ? WHERE action_id = ?",
                (reason, now, action_id),
            )
            _write_event(connection, action_id, "rejected", actor, "ok", {"reason_recorded": True})
        else:
            approvals = connection.execute(
                "SELECT COUNT(*) FROM action_approvals WHERE action_id = ? AND decision = 'approved'", (action_id,)
            ).fetchone()[0]
            if approvals >= row["required_approvals"]:
                connection.execute(
                    "UPDATE privileged_actions SET status = 'approved', updated_at = ? WHERE action_id = ?",
                    (now, action_id),
                )
            _write_event(
                connection, action_id, "approved", actor, "ok",
                {"approvals": approvals, "required": row["required_approvals"]},
            )
        return _view(connection, action_id)


def approve(database_path: Path, actor: ActorIn, action_id: str) -> dict:
    return _decide(database_path, actor, action_id, "approved", None)


def reject(database_path: Path, actor: ActorIn, action_id: str, reason: str) -> dict:
    check_free_text(reason, "reason")
    return _decide(database_path, actor, action_id, "rejected", reason)


def execute(database_path: Path, actor: ActorIn, action_id: str) -> dict:
    with _transaction(database_path) as connection:
        if not is_action_id(action_id):
            _refuse(connection, action_id, "execute", actor, "unknown action")
        row = _load(connection, action_id)
        if row is None:
            _refuse(connection, action_id, "execute", actor, "unknown action")
        if actor.role not in ROLES:
            _refuse(connection, action_id, "execute", actor, "role may not execute actions", AuthorizationError)
        if row["status"] != "approved":
            _refuse(connection, action_id, "execute", actor, f"action is {row['status']}; only approved actions run")

        # Every refusal check comes before the first simulator write.
        if row["action_type"] == "payout_hold":
            if simulator.merchant_on_hold(connection, row["target"]):
                _refuse(connection, action_id, "execute", actor, "merchant is already on payout hold")
        elif row["action_type"] == "refund":
            found = _refundable_remaining(connection, row["target"])
            if found is None or Decimal(row["amount"]) > found[0]:
                _refuse(connection, action_id, "execute", actor, "refund exceeds the refundable amount")
        else:
            dispute = connection.execute(
                "SELECT status FROM disputes WHERE dispute_id = ?", (row["target"],)
            ).fetchone()
            if dispute is None or dispute["status"] != "open":
                _refuse(connection, action_id, "execute", actor, "dispute is not open")
            other = connection.execute(
                """
                SELECT 1 FROM privileged_actions
                WHERE action_type = 'representment' AND target = ? AND action_id != ?
                  AND status IN ('approved', 'executed', 'verified')
                """,
                (row["target"], action_id),
            ).fetchone()
            if other is not None:
                _refuse(connection, action_id, "execute", actor, "dispute already has a representment in progress")

        now = _now()
        if row["action_type"] == "payout_hold":
            simulator.apply_payout_hold(connection, row["target"], action_id, now)
        elif row["action_type"] == "refund":
            simulator.issue_refund(connection, action_id, row["target"], Decimal(row["amount"]), now)
        else:
            simulator.submit_representment(
                connection, action_id, row["target"], row["draft_id"], Decimal(row["amount"]), now
            )
            marked = connection.execute(
                "UPDATE disputes SET status = 'responded' WHERE dispute_id = ? AND status = 'open'",
                (row["target"],),
            ).rowcount
            if marked != 1:
                raise RuntimeError("dispute changed state during submission; transaction rolled back")

        updated = connection.execute(
            """
            UPDATE privileged_actions SET status = 'executed', executed_at = ?, updated_at = ?
            WHERE action_id = ? AND status = 'approved'
            """,
            (now, now, action_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError("action changed state during execution; transaction rolled back")
        _write_event(connection, action_id, "executed", actor, "ok", {"action_type": row["action_type"]})

        if _simulator_matches(connection, row, reversed_state=False):
            connection.execute(
                """
                UPDATE privileged_actions SET status = 'verified', verified_at = ?, updated_at = ?,
                    verification = 'simulator state matches the approved action'
                WHERE action_id = ?
                """,
                (now, now, action_id),
            )
            _write_event(connection, action_id, "verified", actor, "ok", {"matches": True})
        else:
            _write_event(connection, action_id, "verification", actor, "failed", {"matches": False})
        return _view(connection, action_id)


def reverse(database_path: Path, actor: ActorIn, action_id: str, reason: str) -> dict:
    check_free_text(reason, "reason")
    with _transaction(database_path) as connection:
        if not is_action_id(action_id):
            _refuse(connection, action_id, "reverse", actor, "unknown action")
        row = _load(connection, action_id)
        if row is None:
            _refuse(connection, action_id, "reverse", actor, "unknown action")
        allowed = approver_roles(row["action_type"], _amount(row))
        if actor.role not in allowed:
            _refuse(
                connection, action_id, "reverse", actor,
                "role may not reverse this action type or amount", AuthorizationError,
            )
        if actor.id == row["requested_by"]:
            _refuse(
                connection, action_id, "reverse", actor,
                "requester cannot reverse their own action", AuthorizationError,
            )
        if row["status"] not in ("executed", "verified"):
            _refuse(connection, action_id, "reverse", actor, f"action is {row['status']}; only executed actions reverse")

        now = _now()
        if row["action_type"] == "payout_hold":
            changed = simulator.release_payout_hold(connection, row["target"], action_id, now)
        elif row["action_type"] == "refund":
            changed = simulator.reverse_refund(connection, action_id, now)
        else:
            changed = simulator.withdraw_representment(connection, action_id, now)
            connection.execute(
                "UPDATE disputes SET status = 'open' WHERE dispute_id = ? AND status = 'responded'",
                (row["target"],),
            )
        if changed != 1:
            raise RuntimeError("simulator state did not match the action; transaction rolled back")

        connection.execute(
            """
            UPDATE privileged_actions SET status = 'reversed', reversed_at = ?, updated_at = ?, reversal_reason = ?
            WHERE action_id = ?
            """,
            (now, now, reason, action_id),
        )
        verified = _simulator_matches(connection, row, reversed_state=True)
        _write_event(connection, action_id, "reversed", actor, "ok", {"simulator_reverted": verified})
        return _view(connection, action_id)


def show(database_path: Path, action_id: str) -> dict:
    """Read one action with its approvals and audit events. Read-only: writes no audit event."""
    with _transaction(database_path) as connection:
        if not is_action_id(action_id) or _load(connection, action_id) is None:
            raise WorkflowError("unknown action")
        return _view(connection, action_id)


def list_actions(database_path: Path, status: str | None = None) -> list[dict]:
    with _transaction(database_path) as connection:
        if status is None:
            rows = connection.execute(
                "SELECT action_id FROM privileged_actions ORDER BY created_at, action_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT action_id FROM privileged_actions WHERE status = ? ORDER BY created_at, action_id",
                (status,),
            ).fetchall()
        return [_view(connection, row["action_id"]) for row in rows]
