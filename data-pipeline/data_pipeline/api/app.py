"""Copilot API: routes, validation and error mapping. No sockets here, so tests can call dispatch() directly.

Contract:
- Every route except /health and the console files needs an active session in X-Session-Id.
  The gateway checks it on every call. A revoked principal gets 403 on the next request.
- Every call goes through gateway.handle, so every allowed call and every denial is audited.
- POST /v1/actions needs an Idempotency-Key header that matches the body's idempotency_key. Replaying
  the same key with the same proposal returns the existing action; a different proposal under a used
  key is refused by the workflow.
- The decision routes (POST /v1/actions/{id}/approve, reject, execute, reverse, and the same tools under
  /v1/tools/), POST /v1/chat and /v1/tools/draft_dispute need an Idempotency-Key header. Replays return
  the stored response; see idempotency.py. Reads and the audit-only reveal/unmask tools are not keyed.
- Input is validated before any tool runs. Bodies are capped at 16 KiB and must be JSON objects.
- Errors use fixed reasons. A response never echoes a request value that failed validation.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..gateway import store
from ..gateway.gateway import GatewayDenied, handle
from . import chat, idempotency, resources

MAX_BODY_BYTES = 16 * 1024
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/console": ("index.html", "text/html; charset=utf-8"),
    "/static/console.js": ("console.js", "application/javascript; charset=utf-8"),
    "/static/console.css": ("console.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}
SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
ACTION_PATH = re.compile(r"^/v1/actions/([0-9a-f-]{36})/(approve|reject|execute|reverse)$")
CASE_PATH = re.compile(r"^/v1/cases/(CASE-[0-9A-F]{16})$")
DECISIONS_WITH_REASON = ("reject", "reverse")
ACTION_TOOL = {"approve": "approve_action", "reject": "reject_action",
               "execute": "execute_action", "reverse": "reverse_action"}
DECISION_TOOLS = frozenset(ACTION_TOOL.values())
# Gateway tools that write state. Reads and audit-only calls (reveal_card_data, unmask) are not keyed.
KEYED_TOOLS = DECISION_TOOLS | {
    "draft_dispute", "decide_case", "review_case", "propose_threshold", "decide_threshold",
}


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    message: str = Field(min_length=1, max_length=500)
    case_id: str | None = Field(default=None, pattern=r"^CASE-[0-9A-F]{16}$")


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    reason: str = Field(min_length=5, max_length=300)


@dataclass
class Response:
    status: int
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


def _json(status: int, payload: Any) -> Response:
    return Response(status, json.dumps(payload, default=str, sort_keys=True).encode("utf-8"))


def _error(status: int, message: str) -> Response:
    return _json(status, {"error": message})


def _parse_body(body: bytes, headers: Mapping[str, str], required: bool) -> tuple[dict | None, Response | None]:
    """Return (object, None) or (None, error response). An empty body is {} when not required."""
    if not body:
        if required:
            return None, _error(400, "a JSON body is required")
        return {}, None
    if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return None, _error(415, "content type must be application/json")
    if len(body) > MAX_BODY_BYTES:
        return None, _error(413, "request body too large")
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error(400, "body is not valid JSON")
    if not isinstance(parsed, dict):
        return None, _error(400, "body must be a JSON object")
    return parsed, None


def _gateway_error(error: GatewayDenied) -> Response:
    reason = str(error)
    # Validation failures are refusals the gateway has already logged. They are 422, not 403.
    if reason.startswith("invalid") or "must be" in reason:
        return _error(422, reason)
    return _error(403, reason)


def _session(headers: Mapping[str, str]) -> str | None:
    value = headers.get("x-session-id", "")
    return value if SESSION_ID.match(value) else None


def dispatch(
    database_path: Path, method: str, path: str, headers: Mapping[str, str], body: bytes = b""
) -> Response:
    """Route one request. Headers are lower-cased by the caller."""
    headers = {k.lower(): v for k, v in headers.items()}
    path, _, query = path.partition("?")
    params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)

    if method == "GET" and path == "/health":
        return _json(200, {"status": "ok"})
    if method == "GET" and path in STATIC_FILES:
        name, content_type = STATIC_FILES[path]
        return Response(200, (STATIC_DIR / name).read_bytes(), content_type)
    if path.startswith("/v1/") or path == "/v1":
        session_id = _session(headers)
        if session_id is None:
            return _error(401, "an active session is required (X-Session-Id)")
        try:
            return _api(database_path, session_id, method, path, params, headers, body)
        except GatewayDenied as error:
            return _gateway_error(error)
    return _error(404, "not found")


def _call(database_path: Path, session_id: str, tool: str, args: dict | None = None) -> Any:
    return handle(database_path, session_id, tool, args or {})["result"]


def _api(database_path, session_id, method, path, params, headers, body) -> Response:
    if path == "/v1/me":
        if method != "GET":
            return _error(405, "method not allowed")
        return _json(200, _call(database_path, session_id, "whoami"))

    if path == "/v1/queue":
        if method != "GET":
            return _error(405, "method not allowed")
        window = params.get("window_hours", "48")
        try:
            hours = float(window)
        except ValueError:
            return _error(422, "window_hours must be a number")
        return _json(200, _call(database_path, session_id, "dispute_queue", {"window_hours": hours}))

    if path == "/v1/cases":
        if method != "GET":
            return _error(405, "method not allowed")
        return _json(200, _call(database_path, session_id, "list_cases"))

    match = CASE_PATH.match(path)
    if match:
        if method != "GET":
            return _error(405, "method not allowed")
        return _json(200, _call(database_path, session_id, "case_detail", {"case_id": match.group(1)}))

    if path == "/v1/actions":
        if method == "GET":
            status = params.get("status")
            return _json(200, _call(database_path, session_id, "list_actions", {"status": status} if status else {}))
        if method != "POST":
            return _error(405, "method not allowed")
        return _propose(database_path, session_id, headers, body)

    match = ACTION_PATH.match(path)
    if match:
        if method != "POST":
            return _error(405, "method not allowed")
        failure = _idempotency_header_failure(headers)
        if failure:
            return failure
        action_id, decision = match.group(1), match.group(2)
        args: dict[str, Any] = {"action_id": action_id}
        if decision in DECISIONS_WITH_REASON:
            parsed, failure = _parse_body(body, headers, required=True)
            if failure:
                return failure
            try:
                args["reason"] = ReasonIn(**parsed).reason
            except ValidationError:
                return _error(422, "reason must be 5 to 300 characters")
        return _write_once(
            database_path, session_id, path, headers, body,
            lambda: _call(database_path, session_id, ACTION_TOOL[decision], args),
        )

    if path == "/v1/chat":
        if method != "POST":
            return _error(405, "method not allowed")
        parsed, failure = _parse_body(body, headers, required=True)
        if failure:
            return failure
        try:
            request = ChatIn(**parsed)
        except ValidationError:
            return _error(422, "message must be 1 to 500 characters; case_id must be a CASE id")
        failure = _idempotency_header_failure(headers)
        if failure:
            return failure
        key = headers["idempotency-key"]
        return _write_once(
            database_path, session_id, path, headers, body,
            lambda: chat.respond(database_path, session_id, request.message, request.case_id, key),
        )

    if path == "/v1/memory":
        if method != "GET":
            return _error(405, "method not allowed")
        case_id = params.get("case_id", "")
        if not re.fullmatch(r"CASE-[0-9A-F]{16}", case_id):
            return _error(422, "case_id must be a CASE id")
        who = _call(database_path, session_id, "whoami")
        _call(database_path, session_id, "case_detail", {"case_id": case_id})
        return _json(200, {"case_id": case_id, "turns": chat.case_memory(database_path, who["principal_id"], case_id)})

    match = re.match(r"^/v1/tools/([a-z_]{3,40})$", path)
    if match:
        if method != "POST":
            return _error(405, "method not allowed")
        if match.group(1) == "propose_action":
            # Proposals must go through POST /v1/actions, which enforces the Idempotency-Key header.
            return _error(400, "use POST /v1/actions to propose an action")
        parsed, failure = _parse_body(body, headers, required=False)
        if failure:
            return failure
        if match.group(1) in KEYED_TOOLS:
            # Decisions and drafts write state, so they get the same idempotency contract as the routes.
            failure = _idempotency_header_failure(headers)
            if failure:
                return failure
            tool, args = match.group(1), parsed or {}
            return _write_once(
                database_path, session_id, path, headers, body,
                lambda: _call(database_path, session_id, tool, args),
            )
        # Tools are dispatched by name; the gateway refuses any name it does not know.
        return _json(200, _call(database_path, session_id, match.group(1), parsed or {}))

    route, path_values, path_matched = resources.match(method, path)
    if route is not None:
        return _resource(database_path, session_id, route, path, path_values, params, headers, body)
    if path_matched:
        return _error(405, "method not allowed")
    return _error(404, "not found")


def _resource(database_path: Path, session_id: str, route: resources.Route, path: str,
              path_values: dict[str, str], query: dict[str, str], headers: Mapping[str, str], body: bytes) -> Response:
    """Turn a REST route into one gateway call. Path values win over body values of the same name.

    Idempotency is scoped by the full request path, so the same key on two different disputes is two requests."""
    args: dict[str, Any] = {}
    if route.body:
        parsed, failure = _parse_body(body, headers, required=True)
        if failure:
            return failure
        args.update(parsed)
    for name, value in query.items():
        if name in route.query_args:
            args[route.query_args[name]] = value
    for name in route.path_args:
        args[name] = path_values[name]
    for name in route.int_args:
        if not args.get(name, "").isdigit():
            return _error(422, f"{name} must be a whole number")
        args[name] = int(args[name])

    def run() -> Any:
        return _call(database_path, session_id, route.tool, args)

    if route.keyed:
        failure = _idempotency_header_failure(headers)
        if failure:
            return failure
        return _write_once(database_path, session_id, path, headers, body, run)
    return _json(200, run())


def _propose(database_path: Path, session_id: str, headers: Mapping[str, str], body: bytes) -> Response:
    key = headers.get("idempotency-key")
    if key is None:
        return _error(400, "Idempotency-Key header is required")
    if not IDEMPOTENCY_KEY.match(key):
        return _error(422, "Idempotency-Key must be 8 to 64 characters: letters, digits, _ or -")
    parsed, failure = _parse_body(body, headers, required=True)
    if failure:
        return failure
    if parsed.get("idempotency_key") != key:
        return _error(422, "idempotency_key in the body must match the Idempotency-Key header")
    action = _call(database_path, session_id, "propose_action", parsed)
    return _json(201, action)


def _idempotency_header_failure(headers: Mapping[str, str]) -> Response | None:
    key = headers.get("idempotency-key")
    if key is None:
        return _error(400, "Idempotency-Key header is required")
    if not IDEMPOTENCY_KEY.match(key):
        return _error(422, "Idempotency-Key must be 8 to 64 characters: letters, digits, _ or -")
    return None


def _write_once(
    database_path: Path,
    session_id: str,
    route: str,
    headers: Mapping[str, str],
    body: bytes,
    run: Callable[[], Any],
) -> Response:
    """Run a write once per Idempotency-Key. Keys are scoped to the session and the route.

    run performs the write and returns the JSON payload. A GatewayDenied (or any error) releases the key."""
    key = headers["idempotency-key"]
    scope = f"{session_id}:{route}"
    claim = idempotency.claim(database_path, scope, key, body)
    if claim.state == "replay":
        return Response(
            claim.status_code or 200, (claim.response or "").encode("utf-8"),
            headers={idempotency.REPLAY_HEADER: "true"},
        )
    if claim.state == "conflict":
        return _error(422, "Idempotency-Key was already used for a different request")
    if claim.state == "unstored":
        return _error(409, "the original response cannot be replayed")
    if claim.state == "in_progress":
        return _error(409, "a request with this Idempotency-Key is still in progress")
    try:
        result = run()
    except BaseException:
        # A refusal or an error changes nothing, so the key is free for a corrected retry.
        idempotency.release(database_path, scope, key)
        raise
    response = _json(200, result)
    idempotency.finish(database_path, scope, key, 200, response.body.decode("utf-8"))
    return response


def prepare_schema(database_path: Path) -> None:
    """Create gateway, memory and idempotency tables once at start-up, so requests do not race on DDL."""
    store.connect(database_path).close()
    chat.ensure_memory(database_path)
    idempotency.ensure_table(database_path)
