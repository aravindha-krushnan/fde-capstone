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
from ..drafting.service import draft_dispute
from ..search.authz import AccessDenied, Principal
from ..search.evidence import dispute_evidence
from ..search.query import Filters, search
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
    return {key: row[key] for key in row.keys() if key != "merchant_id"}


def _search_documents(database_path: Path, principal: Principal, actor: ActorIn, args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str):
        raise GatewayDenied("invalid query")
    filters = Filters(merchant_id=args.get("merchant"), reason_code=args.get("reason"))
    try:
        result = search(database_path, query, principal, filters, k=int(args.get("k", 5)))
    except AccessDenied as error:
        raise GatewayDenied(str(error)) from None
    return {
        "status": result["status"],
        "results": [{"citation": h["citation"], "excerpt": h["excerpt"]} for h in result["results"]],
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


TOOLS: dict[str, Callable[..., Any]] = {
    "lookup_transaction": _lookup_transaction,
    "get_dispute": _get_dispute,
    "search_documents": _search_documents,
    "dispute_evidence": _dispute_evidence,
    "draft_dispute": _draft,
    "propose_action": _propose_action,
    "reveal_card_data": _reveal_card_data,
    "unmask": _unmask,
}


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
