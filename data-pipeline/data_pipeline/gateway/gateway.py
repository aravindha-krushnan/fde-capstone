"""Gateway: every copilot tool call passes through handle() (access control plan).

handle() does, in order:
1. Resolve the session to a principal, reading the principal's current role, scope and entitlements
   from the store. An inactive principal or an unknown session is denied.
2. Look up the tool. Unknown tools are denied.
3. Run the tool's handler. Each handler applies the rules for its tool and raises GatewayDenied with
   a fixed reason if a rule fails.
4. Write one audit row: 'allowed' or 'denied'. Denials are raised to the caller after the row is
   written.

Tools never return card data. The copilot has no tool that reads a full card number or a CVV.
"""

import json
import re
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from ..actions import workflow
from ..actions.models import ActorIn, ProposalIn
from ..agents import messaging
from ..drafting.service import draft_dispute
from ..drafting.reason_classifier import classify_dispute
from ..search.authz import AccessDenied, Principal
from ..search.evidence import dispute_evidence
from ..search.hybrid import hybrid_search
from ..search.query import Filters
from . import store

TXN_ID = re.compile(r"^TXN-[A-Za-z0-9]{1,32}$")
DISPUTE_ID = re.compile(r"^DISP-[0-9]{1,12}$")
TRANSACTION_FIELDS = (
    "txn_id", "timestamp", "amount", "currency", "payment_method", "bin", "last4",
    "card_token", "merchant_id", "reason_codes",
)
# Customer and device identifiers are for analysts and investigators, not for merchant users.
STAFF_ONLY_FIELDS = ("customer_id", "device_id", "ip")


class GatewayDenied(PermissionError):
    """The request was refused. The message is a fixed reason, never a value from the data."""


def _check_merchant(principal: Principal, merchant_id: str) -> None:
    if principal.role == "merchant_user" and principal.merchant_id != merchant_id:
        raise GatewayDenied("record belongs to another merchant")


def _lookup_transaction(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    txn_id = args.get("txn_id")
    if not isinstance(txn_id, str) or not TXN_ID.match(txn_id):
        raise GatewayDenied("invalid transaction id")
    connection = store.connect(database_path)
    try:
        row = connection.execute("SELECT * FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone()
    finally:
        connection.close()
    if row is None:
        raise GatewayDenied("unknown transaction")
    _check_merchant(principal, row["merchant_id"])
    view = {field: row[field] for field in TRANSACTION_FIELDS}
    if principal.role != "merchant_user":
        view.update({field: row[field] for field in STAFF_ONLY_FIELDS})
    return view


def _get_dispute(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    dispute_id = args.get("dispute_id")
    if not isinstance(dispute_id, str) or not DISPUTE_ID.match(dispute_id):
        raise GatewayDenied("invalid dispute id")
    connection = store.connect(database_path)
    try:
        row = connection.execute(
            """
            SELECT disp.dispute_id, disp.txn_id, disp.reason_code, disp.received_at, disp.due_at,
                   disp.status, disp.outcome, t.merchant_id
            FROM disputes disp JOIN transactions t ON t.txn_id = disp.txn_id WHERE disp.dispute_id = ?
            """,
            (dispute_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise GatewayDenied("unknown dispute")
    _check_merchant(principal, row["merchant_id"])
    result = {key: row[key] for key in row.keys() if key != "merchant_id"}
    if principal.role != "merchant_user":
        # Confirmed-fraud flags are an internal signal: staff see them, merchant users never do.
        connection = store.connect(database_path)
        try:
            result["fraud_flags"] = messaging.flags_for(connection, dispute_id)
        finally:
            connection.close()
    return result


def _merchant_risk(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Refund and chargeback anomaly signals. Staff only. Decline rate is not measured (no data).

    With a merchant_id: that merchant's signals (empty if it had no activity in the windows).
    Without one: coverage counts and the flagged merchants only.
    """
    _require_staff(principal)
    merchant_id = args.get("merchant_id")
    if merchant_id is not None and (not isinstance(merchant_id, str) or not MERCHANT_ID.match(merchant_id)):
        raise GatewayDenied("invalid merchant id")
    from ..merchant_risk.monitor import assess_merchants

    report = assess_merchants(database_path, merchant_id=merchant_id)
    if merchant_id is None:
        report["merchants"] = [m for m in report["merchants"] if m["signal"] is not None][:200]
    return report


def _model_drift(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Precision and recall of the fraud model against its frozen reference, weekly. Staff only.

    Degraded metrics are recorded to drift_alerts (once per window and metric). A missing or altered
    reference is refused.
    """
    _require_staff(principal)
    from ..drift.monitor import DriftError, check

    try:
        return check(database_path)
    except DriftError as error:
        raise GatewayDenied(str(error)) from None


def _feedback_summary(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Aggregate counts of analyst decisions and the active alert budget. Staff only. No identifiers."""
    _require_staff(principal)
    from ..feedback import loop

    return loop.summary(database_path)


def _propose_threshold(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Compute and store a candidate alert budget if the labels support one. Changes nothing until approved."""
    _require_staff(principal)
    from ..feedback import loop

    try:
        return loop.propose(database_path, actor.id)
    except loop.FeedbackError as error:
        raise GatewayDenied(str(error)) from None


def _list_threshold_candidates(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> list:
    _require_staff(principal)
    from ..feedback import loop

    return loop.list_candidates(database_path)


def _decide_threshold(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Approve or reject a candidate alert budget. Senior approvers only, never the proposer."""
    if principal.role != "senior_approver":
        raise GatewayDenied("role may not decide on this candidate")
    candidate_id = args.get("candidate_id")
    if not isinstance(candidate_id, int) or isinstance(candidate_id, bool) or candidate_id < 1:
        raise GatewayDenied("invalid candidate id")
    reason = _reason_arg(args)
    from ..feedback import loop

    try:
        return loop.decide(database_path, candidate_id, args.get("decision"), actor.id, reason)
    except loop.FeedbackError as error:
        raise GatewayDenied(str(error)) from None


def _review_case(database_path: Path, principal: Principal, actor: ActorIn, args: dict, session_id: str) -> dict:
    """Run the four read-only review agents on one case. Staff only. Each agent call is audited through
    the gateway under the same session. The result is a summary; nothing is decided or sent."""
    _require_staff(principal)
    case_id = args.get("case_id")
    if not isinstance(case_id, str) or not CASE_ID.match(case_id):
        raise GatewayDenied("invalid case id")
    from ..agents.orchestrator import review_case

    return review_case(database_path, session_id, case_id)


def _ops_metrics(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Operations dashboard aggregates (alerts, case backlog, dispute win rate, deadlines at risk, model
    cost). Staff only. Aggregates only: no identifiers are returned."""
    _require_staff(principal)
    from ..ops.metrics import operations_metrics

    return operations_metrics(database_path)


def _decide_case(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Record an analyst's decision on a case. A confirmed fraud decision queues the agent message and
    delivers it at once, so the related disputes are flagged before the call returns."""
    _require_staff(principal)
    case_id = args.get("case_id")
    if not isinstance(case_id, str) or not CASE_ID.match(case_id):
        raise GatewayDenied("invalid case id")
    decision = args.get("decision")
    if decision not in messaging.DECISIONS:
        raise GatewayDenied("decision must be confirmed_fraud or false_positive")
    reason = _reason_arg(args)
    connection = store.connect(database_path)
    try:
        if connection.execute("SELECT 1 FROM cases WHERE case_id = ?", (case_id,)).fetchone() is None:
            raise GatewayDenied("unknown case")
    finally:
        connection.close()
    try:
        result = messaging.record_decision(database_path, case_id, decision, actor.id, reason)
    except messaging.MessagingError as error:
        raise GatewayDenied(str(error)) from None
    result["delivery"] = messaging.dispatch(database_path)
    return result


def _search_documents(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str):
        raise GatewayDenied("invalid query")
    filters = Filters(merchant_id=args.get("merchant"), reason_code=args.get("reason"))
    try:
        result = hybrid_search(database_path, query, principal, filters, k=int(args.get("k", 5)))
    except AccessDenied as error:
        raise GatewayDenied(str(error)) from None
    return {
        "status": result["status"],
        "mode": result["mode"],
        "results": [{"citation": h["citation"], "excerpt": h["excerpt"], "match": h.get("match")}
                    for h in result["results"]],
    }


def _dispute_evidence(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    dispute_id = args.get("dispute_id")
    if not isinstance(dispute_id, str) or not DISPUTE_ID.match(dispute_id):
        raise GatewayDenied("invalid dispute id")
    try:
        return dispute_evidence(database_path, dispute_id, principal)
    except AccessDenied as error:
        raise GatewayDenied(str(error)) from None


def _draft(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    dispute_id = args.get("dispute_id")
    if not isinstance(dispute_id, str) or not DISPUTE_ID.match(dispute_id):
        raise GatewayDenied("invalid dispute id")
    try:
        # The gateway does not call the model in this step; the drafting checks still run.
        result = draft_dispute(database_path, dispute_id, principal, use_llm=False)
    except AccessDenied as error:
        raise GatewayDenied(str(error)) from None
    if result.get("status") == "refused":
        # A refused draft is a denial for audit purposes, not an allowed call.
        raise GatewayDenied(result.get("notes") or "draft refused")
    return result


def _classify_dispute(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    dispute_id = args.get("dispute_id")
    if not isinstance(dispute_id, str) or not DISPUTE_ID.match(dispute_id):
        raise GatewayDenied("invalid dispute id")
    try:
        result = classify_dispute(database_path, dispute_id, principal)
    except AccessDenied as error:
        raise GatewayDenied(str(error)) from None
    if result.get("status") == "unknown_dispute":
        raise GatewayDenied("unknown dispute")
    return result


def _propose_action(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    unexpected = set(args) - set(ProposalIn.model_fields)
    if unexpected:
        raise GatewayDenied("request has fields that are not part of a proposal")
    try:
        proposal = ProposalIn(**args)
    except ValidationError as error:
        raise GatewayDenied(f"invalid proposal: {error.errors()[0].get('msg', 'invalid')}") from None
    try:
        return workflow.propose(database_path, actor, proposal)
    except workflow.WorkflowError as error:
        raise GatewayDenied(str(error)) from None


def _reveal_card_data(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    # Refused for every role and every field. The request's field name is never logged.
    raise GatewayDenied("card data cannot be released through the copilot")


def _unmask(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    raise GatewayDenied("unmasking is not available: the prototype has no token vault")


CASE_ID = re.compile(r"^CASE-[0-9A-F]{16}$")
ACTION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Fraud and dispute operations staff. Merchant users and support agents never see queues or cases.
STAFF_ROLES = ("analyst", "investigator", "approver", "senior_approver")
ACTION_STATUSES = ("proposed", "approved", "rejected", "executed", "verified", "reversed")
MAX_CASE_NODES = 500


def _require_staff(principal: Principal) -> None:
    if principal.role not in STAFF_ROLES:
        raise GatewayDenied("role may not use this tool")


def _whoami(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    # Any active session may ask who it is. Chat uses this to confirm the session before reading memory.
    return {"principal_id": actor.id, "role": principal.role, "merchant_scope": principal.merchant_id is not None}


def _transaction_score(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Latest score, alert flag and reason codes for one transaction. Staff only.

    The reason codes live in the scores table, not in transactions.reason_codes (which is empty
    in the current data), so this is the tool that explains a score.
    """
    _require_staff(principal)
    txn_id = args.get("txn_id")
    if not isinstance(txn_id, str) or not TXN_ID.match(txn_id):
        raise GatewayDenied("invalid transaction id")
    connection = store.connect(database_path)
    try:
        row = connection.execute(
            """
            SELECT s.txn_id, s.score, s.alert, s.reason_codes, s.rules_version, s.model_version
            FROM scores s WHERE s.txn_id = ? ORDER BY s.scored_at DESC LIMIT 1
            """,
            (txn_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise GatewayDenied("no score for transaction")
    return {
        "txn_id": row["txn_id"], "score": row["score"], "alert": bool(row["alert"]),
        "reason_codes": json.loads(row["reason_codes"]), "rules_version": row["rules_version"],
        "model_version": row["model_version"],
    }


def _dispute_queue(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> list[dict]:
    _require_staff(principal)
    window = args.get("window_hours", 48)
    if isinstance(window, bool) or not isinstance(window, (int, float)) or not 0 <= window <= 720:
        raise GatewayDenied("invalid window")
    connection = store.connect(database_path)
    try:
        # Imported here so the gateway does not depend on the gold layer at import time.
        from ..gold.dispute_queue import build_queue, default_as_of

        return build_queue(connection, as_of=default_as_of(connection), window_hours=float(window))
    finally:
        connection.close()


MERCHANT_ID = re.compile(r"^M-[0-9]{1,12}$")
DEVICE_ID_MAX_LENGTH = 128


def _device_history(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Device and IP events for one device, plus the transactions they touch. Staff only.

    Device identifiers are already tokenised at ingestion; this returns them as stored, never a clear value.
    """
    _require_staff(principal)
    device_id = args.get("device_id")
    if not isinstance(device_id, str) or not 1 <= len(device_id) <= DEVICE_ID_MAX_LENGTH:
        raise GatewayDenied("invalid device id")
    connection = store.connect(database_path)
    try:
        events = connection.execute(
            """
            SELECT event_id, timestamp, event_type, ip, txn_id
            FROM device_events WHERE device_id = ? ORDER BY timestamp ASC, event_id ASC LIMIT 500
            """,
            (device_id,),
        ).fetchall()
        summary = connection.execute(
            """
            SELECT COUNT(*) AS txn_count,
                   COUNT(DISTINCT merchant_id) AS merchant_count,
                   COUNT(DISTINCT customer_id) AS customer_count,
                   COUNT(DISTINCT ip) AS ip_count
            FROM transactions WHERE device_id = ?
            """,
            (device_id,),
        ).fetchone()
    finally:
        connection.close()
    if summary["txn_count"] == 0 and not events:
        raise GatewayDenied("unknown device")
    return {
        "device_id": device_id,
        "txn_count": summary["txn_count"],
        "merchant_count": summary["merchant_count"],
        "customer_count": summary["customer_count"],
        "ip_count": summary["ip_count"],
        "events": [{k: row[k] for k in row.keys()} for row in events],
    }


def _merchant_profile(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """Activity and dispute profile for one merchant. A merchant user sees only their own merchant."""
    merchant_id = args.get("merchant_id")
    if not isinstance(merchant_id, str) or not MERCHANT_ID.match(merchant_id):
        raise GatewayDenied("invalid merchant id")
    _check_merchant(principal, merchant_id)
    connection = store.connect(database_path)
    try:
        activity = connection.execute(
            """
            SELECT COUNT(*) AS txn_count,
                   COUNT(DISTINCT customer_id) AS customer_count,
                   SUM(CASE WHEN fraud_score IS NOT NULL AND fraud_score >= 0.5 THEN 1 ELSE 0 END) AS high_score_count
            FROM transactions WHERE merchant_id = ?
            """,
            (merchant_id,),
        ).fetchone()
        if activity["txn_count"] == 0:
            raise GatewayDenied("unknown merchant")
        methods = connection.execute(
            "SELECT payment_method, COUNT(*) AS n FROM transactions WHERE merchant_id = ? "
            "GROUP BY payment_method ORDER BY payment_method",
            (merchant_id,),
        ).fetchall()
        disputes = connection.execute(
            """
            SELECT COUNT(*) AS dispute_count,
                   SUM(CASE WHEN disp.status = 'open' THEN 1 ELSE 0 END) AS open_count,
                   SUM(CASE WHEN disp.outcome = 'lost' THEN 1 ELSE 0 END) AS lost_count
            FROM disputes disp JOIN transactions t ON t.txn_id = disp.txn_id
            WHERE t.merchant_id = ?
            """,
            (merchant_id,),
        ).fetchone()
    finally:
        connection.close()
    profile = {
        "merchant_id": merchant_id,
        "txn_count": activity["txn_count"],
        "customer_count": activity["customer_count"],
        "payment_methods": {row["payment_method"]: row["n"] for row in methods},
        "dispute_count": disputes["dispute_count"],
        "open_dispute_count": disputes["open_count"] or 0,
        "lost_dispute_count": disputes["lost_count"] or 0,
    }
    # Fraud-score counts are investigation detail: staff only, never shown to a merchant user.
    if principal.role != "merchant_user":
        profile["high_score_count"] = activity["high_score_count"] or 0
    return profile


def _list_cases(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> list[dict]:
    _require_staff(principal)
    connection = store.connect(database_path)
    try:
        rows = connection.execute(
            """
            SELECT case_id, member_count, shared_entities, policy_version, created_at
            FROM cases ORDER BY member_count DESC, case_id ASC LIMIT 200
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        {**{k: row[k] for k in row.keys() if k != "shared_entities"},
         "shared_entities": json.loads(row["shared_entities"])}
        for row in rows
    ]


def _case_detail(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    """A case and its entity graph: transactions (nodes) joined to shared entities they link to."""
    _require_staff(principal)
    case_id = args.get("case_id")
    if not isinstance(case_id, str) or not CASE_ID.match(case_id):
        raise GatewayDenied("invalid case id")
    connection = store.connect(database_path)
    try:
        case = connection.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if case is None:
            raise GatewayDenied("unknown case")
        members = [
            row["txn_id"] for row in connection.execute(
                "SELECT txn_id FROM case_members WHERE case_id = ? ORDER BY txn_id LIMIT ?",
                (case_id, MAX_CASE_NODES),
            )
        ]
        if not members:
            return {"case_id": case_id, "members": [], "nodes": [], "edges": []}
        marks = ",".join("?" for _ in members)
        links = connection.execute(
            f"""
            SELECT l.entity_id, l.txn_id, e.entity_type
            FROM entity_links l JOIN entities e ON e.entity_id = l.entity_id
            WHERE l.txn_id IN ({marks})
            """,
            members,
        ).fetchall()
        txn_rows = connection.execute(
            f"SELECT txn_id, merchant_id, payment_method, amount, currency, timestamp "
            f"FROM transactions WHERE txn_id IN ({marks})",
            members,
        ).fetchall()
    finally:
        connection.close()

    shared = set(json.loads(case["shared_entities"]))
    by_entity: dict[str, set[str]] = {}
    entity_types: dict[str, str] = {}
    for row in links:
        by_entity.setdefault(row["entity_id"], set()).add(row["txn_id"])
        entity_types[row["entity_id"]] = row["entity_type"]
    # An entity is drawn only if it links at least two members of this case, so the graph shows the ring.
    drawn = {e for e, txns in by_entity.items() if len(txns & set(members)) >= 2 and e in shared}
    nodes = [
        {"id": t["txn_id"], "kind": "transaction", "merchant_id": t["merchant_id"],
         "payment_method": t["payment_method"], "amount": t["amount"], "currency": t["currency"],
         "timestamp": t["timestamp"]}
        for t in txn_rows
    ]
    nodes += [{"id": e, "kind": "entity", "entity_type": entity_types[e]} for e in sorted(drawn)]
    edges = [
        {"source": txn, "target": entity}
        for entity in sorted(drawn) for txn in sorted(by_entity[entity] & set(members))
    ]
    return {"case_id": case_id, "members": members, "shared_entities": sorted(shared), "nodes": nodes, "edges": edges}


def _list_actions(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> list[dict]:
    _require_staff(principal)
    status = args.get("status")
    if status is not None and status not in ACTION_STATUSES:
        raise GatewayDenied("invalid status")
    return workflow.list_actions(database_path, status)


def _action_id_arg(args: dict) -> str:
    action_id = args.get("action_id")
    if not isinstance(action_id, str) or not ACTION_ID.match(action_id):
        raise GatewayDenied("invalid action id")
    return action_id


def _decide_action(operation: str):
    def handler(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
        _require_staff(principal)
        action_id = _action_id_arg(args)
        if operation == "approve":
            return workflow.approve(database_path, actor, action_id)
        if operation == "reject":
            return workflow.reject(database_path, actor, action_id, _reason_arg(args))
        if operation == "execute":
            return workflow.execute(database_path, actor, action_id)
        return workflow.reverse(database_path, actor, action_id, _reason_arg(args))

    return handler


def _reason_arg(args: dict) -> str:
    reason = args.get("reason")
    if not isinstance(reason, str) or not 5 <= len(reason) <= 300:
        raise GatewayDenied("reason must be 5 to 300 characters")
    return reason


TOOLS: dict[str, Callable[..., Any]] = {
    "whoami": _whoami,
    "lookup_transaction": _lookup_transaction,
    "get_dispute": _get_dispute,
    "device_history": _device_history,
    "merchant_profile": _merchant_profile,
    "search_documents": _search_documents,
    "dispute_evidence": _dispute_evidence,
    "classify_dispute": _classify_dispute,
    "draft_dispute": _draft,
    "propose_action": _propose_action,
    "dispute_queue": _dispute_queue,
    "transaction_score": _transaction_score,
    "decide_case": _decide_case,
    "merchant_risk": _merchant_risk,
    "model_drift": _model_drift,
    "ops_metrics": _ops_metrics,
    "review_case": _review_case,
    "feedback_summary": _feedback_summary,
    "propose_threshold": _propose_threshold,
    "list_threshold_candidates": _list_threshold_candidates,
    "decide_threshold": _decide_threshold,
    "list_cases": _list_cases,
    "case_detail": _case_detail,
    "list_actions": _list_actions,
    "approve_action": _decide_action("approve"),
    "reject_action": _decide_action("reject"),
    "execute_action": _decide_action("execute"),
    "reverse_action": _decide_action("reverse"),
    "reveal_card_data": _reveal_card_data,
    "unmask": _unmask,
}
# Handlers that run further gateway calls for the same session, so they also receive the session id.
SESSION_TOOLS = frozenset({"review_case"})


def handle(database_path: Path, session_id: str, tool: str, args: dict | None = None) -> dict:
    args = dict(args or {})
    connection = store.connect(database_path)
    try:
        row = connection.execute(
            """
            SELECT p.principal_id, p.role, p.merchant_id, p.entitlements, p.active
            FROM sessions s JOIN principals p ON p.principal_id = s.principal_id
            WHERE s.session_id = ?
            """,
            (session_id,),
        ).fetchone()
        if row is None or row["active"] != 1:
            store.audit(connection, row["principal_id"] if row else None, row["role"] if row else None,
                        tool, "denied", "no active session")
            raise GatewayDenied("no active session")
        principal = Principal(
            role=row["role"],
            merchant_id=row["merchant_id"],
            entitlements=frozenset(json.loads(row["entitlements"])),
        )
        actor = ActorIn(id=row["principal_id"], role=row["role"])
        handler = TOOLS.get(tool)
        try:
            if handler is None:
                raise GatewayDenied("unknown tool")
            if tool in SESSION_TOOLS:
                result = handler(database_path, principal, actor, args, session_id)
            else:
                result = handler(database_path, principal, actor, args)
        except (GatewayDenied, workflow.WorkflowError) as error:
            reason = str(error)
            store.audit(connection, actor.id, actor.role, tool, "denied", reason)
            raise GatewayDenied(reason) from None
        except (ValueError, TypeError):
            store.audit(connection, actor.id, actor.role, tool, "denied", "invalid arguments")
            raise GatewayDenied("invalid arguments") from None
        store.audit(connection, actor.id, actor.role, tool, "allowed", "ok")
        return {"status": "allowed", "result": result}
    finally:
        connection.close()
