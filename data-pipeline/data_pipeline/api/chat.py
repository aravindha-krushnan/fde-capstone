"""Copilot chat: free-text requests routed to gateway tools, with case-scoped memory.

Routing is deterministic (regular expressions, no model call). Each turn:
1. Checks the session with the gateway's whoami tool, so a revoked principal is refused at once.
2. Picks one intent and calls the matching gateway tool. Every call is audited by the gateway.
3. Writes one memory row for the turn when a case is given: the intent, the identifier it acted on
   (a pseudonymous ID such as TXN-, DISP-, M- or CASE-), the tool and the outcome. The message text is
   never stored, so memory cannot hold a card number or a name typed by the user.

Memory is read and written only for the caller's own principal and the requested case. Case-scoped
turns first call case_detail through the gateway, which checks the caller is staff and the case exists.

Intents that need a model are not routed here. Free-text evidence questions go to hybrid search,
which abstains when nothing authorised matches.
"""

import re
import uuid
from pathlib import Path
from typing import Any

from ..gateway import store
from ..gateway.gateway import GatewayDenied, handle

MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS copilot_memory (
    memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
    principal_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    intent TEXT NOT NULL,
    target TEXT,
    tool TEXT,
    outcome TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied', 'none')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_copilot_memory_case ON copilot_memory(principal_id, case_id);
"""
MEMORY_LIMIT = 20

LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]?\d){11,18}(?!\d)")
IDENTIFIER = re.compile(r"\b(?:TXN-[A-Za-z0-9]{1,32}|DISP-[0-9]{1,12}|M-[0-9]{1,12}|CASE-[0-9A-Za-z-]{1,60})\b")
CARD_WORDS = re.compile(r"\b(card number|full card|card no|pan|cvv|cvc|security code)\b", re.I)
DEADLINE_WORDS = re.compile(r"deadline|\bdue\b|overdue|miss|queue|priorit", re.I)
DRAFT_WORDS = re.compile(r"draft|representment|letter|respon", re.I)
EVIDENCE_WORDS = re.compile(r"evidence|assemble|proof", re.I)
HOLD_WORDS = re.compile(r"\bhold\b", re.I)
RISK_WORDS = re.compile(r"refund rate|decline rate|triple|spike|merchant risk|why did", re.I)
DECIDE_WORDS = re.compile(r"\b(approve|reject|execute|reverse)\b", re.I)
REASON_WORDS = re.compile(r"reason code|classif|what kind of dispute|which reason", re.I)
HISTORY_WORDS = re.compile(r"history|what did we|so far|already checked", re.I)
# Filler words match almost every chunk under OR-style keyword search, so they are dropped before search.
STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i in is it me my of on or our please should so that "
    "the this to was what when where which who why will with you your about any there their".split()
)


def ensure_memory(database_path: Path) -> None:
    connection = store.connect(database_path)
    try:
        connection.executescript(MEMORY_SCHEMA)
    finally:
        connection.close()


def _call(database_path: Path, session_id: str, tool: str, args: dict | None = None) -> dict:
    return handle(database_path, session_id, tool, args or {})["result"]


def _ids(message: str, pattern: re.Pattern) -> list[str]:
    return pattern.findall(message)


def _remember(database_path: Path, principal_id: str, case_id: str | None, intent: str,
              target: str | None, tool: str | None, outcome: str) -> None:
    if case_id is None:
        return
    connection = store.connect(database_path)
    try:
        connection.execute(
            """
            INSERT INTO copilot_memory (principal_id, case_id, intent, target, tool, outcome, created_at)
            VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            """,
            (principal_id, case_id, intent, target, tool, outcome),
        )
    finally:
        connection.close()


def case_memory(database_path: Path, principal_id: str, case_id: str) -> list[dict[str, Any]]:
    connection = store.connect(database_path)
    try:
        rows = connection.execute(
            """
            SELECT intent, target, tool, outcome, created_at FROM copilot_memory
            WHERE principal_id = ? AND case_id = ? ORDER BY memory_id DESC LIMIT ?
            """,
            (principal_id, case_id, MEMORY_LIMIT),
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in reversed(rows)]


def _result(reply: str, intent: str, tool: str | None, outcome: str, **extra: Any) -> dict[str, Any]:
    return {"reply": reply, "intent": intent, "tool": tool, "outcome": outcome, **extra}


def _denied(error: GatewayDenied, intent: str, tool: str) -> dict[str, Any]:
    return _result(f"Refused: {error}.", intent, tool, "denied")


def respond(
    database_path: Path, session_id: str, message: str, case_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Route one chat message. Raises GatewayDenied if the session is not active or case access fails.

    idempotency_key is the client's key for a proposal. Without one, every hold request is a new proposal.
    """
    who = _call(database_path, session_id, "whoami")
    principal_id = who["principal_id"]
    if case_id is not None:
        # Staff-only, and confirms the case exists. Denied for merchant users and support agents.
        _call(database_path, session_id, "case_detail", {"case_id": case_id})

    key = idempotency_key or "chat-" + uuid.uuid4().hex
    result = _route(database_path, session_id, principal_id, message, case_id, key)
    _remember(database_path, principal_id, case_id, result["intent"], result.get("target"),
              result.get("tool"), result["outcome"])
    result.pop("target", None)
    result["case_id"] = case_id
    return result


def _route(
    database_path: Path, session_id: str, principal_id: str, message: str, case_id: str | None, key: str,
) -> dict[str, Any]:
    # 1. Card data. The gateway refuses and logs. The message itself is never echoed or stored.
    stripped = IDENTIFIER.sub(" ", message)
    if CARD_WORDS.search(message) or LONG_NUMBER.search(stripped):
        field = "cvv" if re.search(r"cvv|cvc|security code", message, re.I) else "pan"
        try:
            _call(database_path, session_id, "reveal_card_data", {"field": field})
        except GatewayDenied as error:
            note = " A number that looks like a card number was in the message; it was not stored or repeated." \
                if LONG_NUMBER.search(stripped) else ""
            return _result(
                "I can't give out card numbers or CVVs. The request was refused and logged. "
                "Use the card token, BIN or last four digits shown on the transaction instead." + note,
                "card_data_request", "reveal_card_data", "denied",
            )

    if HISTORY_WORDS.search(message):
        if case_id is None:
            return _result("Give a case to see its history.", "history", None, "none")
        history = case_memory(database_path, principal_id, case_id)
        return _result(f"{len(history)} earlier copilot turn(s) on this case.", "history", None, "allowed",
                       history=history)

    txns = _ids(message, re.compile(r"\bTXN-[A-Za-z0-9]{1,32}\b"))
    disputes = _ids(message, re.compile(r"\bDISP-[0-9]{1,12}\b"))
    merchants = _ids(message, re.compile(r"\bM-[0-9]{1,12}\b"))

    if disputes and DRAFT_WORDS.search(message):
        return _dispute_draft(database_path, session_id, disputes[0])
    if disputes and REASON_WORDS.search(message):
        return _classify(database_path, session_id, disputes[0])
    if disputes and EVIDENCE_WORDS.search(message):
        return _dispute_evidence(database_path, session_id, disputes[0])
    if disputes:
        return _dispute_status(database_path, session_id, disputes[0])
    if txns:
        return _transaction(database_path, session_id, txns[0])
    if merchants and HOLD_WORDS.search(message):
        return _propose_hold(database_path, session_id, merchants[0], case_id, key)
    if DEADLINE_WORDS.search(message):
        return _deadlines(database_path, session_id)
    if RISK_WORDS.search(message):
        return _result(
            "Merchant risk monitoring (refund, decline and chargeback ratio anomalies) is not built in this "
            "prototype. I can't say whether the refund rate is fraud, operational or abuse.",
            "merchant_risk", None, "none",
        )
    if DECIDE_WORDS.search(message):
        return _result(
            "The copilot does not approve, reject or run actions. Use the approval queue; a second approver is "
            "needed for high-impact actions.",
            "decision_request", None, "none",
        )
    return _search(database_path, session_id, message)


def _transaction(database_path: Path, session_id: str, txn_id: str) -> dict[str, Any]:
    try:
        view = _call(database_path, session_id, "lookup_transaction", {"txn_id": txn_id})
    except GatewayDenied as error:
        return _denied(error, "transaction", "lookup_transaction") | {"target": txn_id}
    reasons = ", ".join(view.get("reason_codes") or []) or "none"
    reply = (f"{txn_id}: {view['amount']} {view['currency']} via {view['payment_method']} at {view['merchant_id']}. "
             f"Reason codes: {reasons}.")
    return _result(reply, "transaction", "lookup_transaction", "allowed", target=txn_id, data=view)


def _dispute_status(database_path: Path, session_id: str, dispute_id: str) -> dict[str, Any]:
    try:
        view = _call(database_path, session_id, "get_dispute", {"dispute_id": dispute_id})
    except GatewayDenied as error:
        return _denied(error, "dispute_status", "get_dispute") | {"target": dispute_id}
    reply = (f"{dispute_id}: {view['reason_code']}, status {view['status']}, due {view['due_at']}"
             f"{', outcome ' + view['outcome'] if view.get('outcome') else ''}.")
    return _result(reply, "dispute_status", "get_dispute", "allowed", target=dispute_id, data=view)


def _dispute_evidence(database_path: Path, session_id: str, dispute_id: str) -> dict[str, Any]:
    try:
        view = _call(database_path, session_id, "dispute_evidence", {"dispute_id": dispute_id})
    except GatewayDenied as error:
        return _denied(error, "dispute_evidence", "dispute_evidence") | {"target": dispute_id}
    missing = view.get("missing") or []
    reply = (f"{dispute_id} evidence: {len(view.get('present', []))} required item(s) present"
             + (f"; missing: {', '.join(missing)}." if missing else "; nothing missing."))
    return _result(reply, "dispute_evidence", "dispute_evidence", "allowed", target=dispute_id, data=view)


def _classify(database_path: Path, session_id: str, dispute_id: str) -> dict[str, Any]:
    try:
        view = _call(database_path, session_id, "classify_dispute", {"dispute_id": dispute_id})
    except GatewayDenied as error:
        return _denied(error, "classify", "classify_dispute") | {"target": dispute_id}
    if view["suggested_reason_code"] == "unclassified":
        reply = (f"{dispute_id} recorded as {view['recorded_reason_code']}. The evidence has no cue for any reason "
                 "code, so I can't suggest one.")
    else:
        agree = "agrees with" if view["agrees"] else "differs from"
        reply = (f"{dispute_id}: the evidence suggests {view['suggested_reason_code']}, which {agree} the recorded "
                 f"{view['recorded_reason_code']} (cues: {', '.join(view['matched_cues'])}).")
    return _result(reply, "classify", "classify_dispute", "allowed", target=dispute_id, data=view)


def _dispute_draft(database_path: Path, session_id: str, dispute_id: str) -> dict[str, Any]:
    try:
        view = _call(database_path, session_id, "draft_dispute", {"dispute_id": dispute_id})
    except GatewayDenied as error:
        return _denied(error, "draft", "draft_dispute") | {"target": dispute_id}
    reply = (f"Draft for {dispute_id} is {view.get('status', 'ready')}. It is a suggestion for the analyst; "
             "nothing is submitted. Propose a representment to send it for approval.")
    return _result(reply, "draft", "draft_dispute", "allowed", target=dispute_id, data=view)


def _deadlines(database_path: Path, session_id: str) -> dict[str, Any]:
    try:
        queue = _call(database_path, session_id, "dispute_queue", {"window_hours": 48})
    except GatewayDenied as error:
        return _denied(error, "deadlines", "dispute_queue")
    at_risk = [item for item in queue if item["demo_priority"]]
    if not at_risk:
        reply = "No open disputes are overdue or due in the next 48 hours."
    else:
        def when(item: dict) -> str:
            return "overdue" if item["overdue"] else f"{item['hours_until_due']:.1f} h left"
        head = ", ".join(f"{i['dispute_id']} ({when(i)})" for i in at_risk[:5])
        reply = f"{len(at_risk)} open dispute(s) are overdue or due within 48 hours: {head}."
    return _result(reply, "deadlines", "dispute_queue", "allowed", data={"queue": queue[:20]})


def _propose_hold(
    database_path: Path, session_id: str, merchant_id: str, case_id: str | None, key: str,
) -> dict[str, Any]:
    args = {
        "action_type": "payout_hold",
        "target": merchant_id,
        "reason": "Payout hold requested in copilot chat; the approver must review the cited evidence first.",
        "expected_impact": "Payouts to the merchant are paused until a second approver decides.",
        "rollback_plan": "Release the hold through the approval workflow (reverse the action in the simulator).",
        "idempotency_key": key,
    }
    if case_id is not None:
        args["case_id"] = case_id
    try:
        action = _call(database_path, session_id, "propose_action", args)
    except GatewayDenied as error:
        return _denied(error, "payout_hold", "propose_action") | {"target": merchant_id}
    reply = (f"Payout hold on {merchant_id} is proposed as action {action['action_id']} "
             f"(status {action['status']}). It needs {action['required_approvals']} approver(s) and does not run "
             "until they approve it.")
    return _result(reply, "payout_hold", "propose_action", "allowed", target=merchant_id, data=action)


def _search(database_path: Path, session_id: str, message: str) -> dict[str, Any]:
    terms = [t for t in re.findall(r"[A-Za-z0-9]{2,}", message.lower()) if t not in STOPWORDS]
    if not terms:
        return _result("I don't have evidence for that in the documents you can access.", "search", None, "none")
    try:
        found = _call(database_path, session_id, "search_documents", {"query": " ".join(terms)[:500], "k": 3})
    except GatewayDenied as error:
        return _denied(error, "search", "search_documents")
    if found["status"] != "ok" or not found["results"]:
        return _result("I don't have evidence for that in the documents you can access.", "search",
                       "search_documents", "allowed", data=found)
    cites = ", ".join(r["citation"] for r in found["results"])
    prefix = ""
    return _result(f"{prefix}Found {len(found['results'])} cited passage(s): {cites}.", "search",
                   "search_documents", "allowed", data=found)
