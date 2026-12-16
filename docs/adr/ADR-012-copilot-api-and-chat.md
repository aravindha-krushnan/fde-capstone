# ADR-012: Copilot API, chat routing and case memory (standard library transport)

**Status:** Accepted (2026-12-16). Built and tested in-process and over a loopback socket. Not authenticated: sessions are issued by an operator command.

## Context

The brief's basic requirement asks for APIs with input validation and idempotency keys, a copilot chat with tool-calling, memory scoped to a case, and a simple analyst console. Until now the gateway was a Python function with no transport, and there was no chat or console.

## Options considered

1. **FastAPI or Flask with an ASGI/WSGI server.** Standard, but adds dependencies and a second framework to pin and review.
2. **Standard library `ThreadingHTTPServer`.** No new dependency. Less featureful, so the code does the work: body caps, content-type checks, and fixed error messages.
3. **Free-text chat with an LLM that chooses tools.** Flexible, but a model would see the request text and needs an outage path. The brief says scoring never depends on an LLM, and chat requests can carry sensitive text.
4. **Deterministic intent routing to gateway tools.** Regular expressions pick one intent and one tool. No model call, so no prompt leakage and nothing to be unavailable.

## Decision

- **Transport:** option 2. `data_pipeline/api/app.py` holds all logic in `dispatch()`, which takes plain values, so tests need no socket. `server.py` is a thin wrapper that binds to loopback only and refuses other hosts.
- **Every request goes through `gateway.handle()`.** The gateway checks the session on each call and audits every allowed call and every denial. New tools: `whoami`, `dispute_queue`, `list_cases`, `case_detail`, `list_actions`, and the approve, reject, execute and reverse decisions. Queues, cases and decisions are staff-only. Merchant users and support agents are refused.
- **Idempotency.** `POST /v1/actions` requires an `Idempotency-Key` header that matches the body's `idempotency_key`. Replays return the existing action. A used key with a different proposal is refused by the workflow. The generic tool route refuses `propose_action`, so proposals cannot skip the header.
- **Validation.** Bodies are JSON objects, capped at 16 KiB, with a content-type check. Pydantic models forbid extra fields and hide input values in errors. Path IDs are checked against fixed patterns. Errors use fixed messages.
- **Chat routing.** One intent per message, checked in this order: card data, history, dispute draft or evidence or status, transaction, payout hold, deadlines, merchant risk, decisions, then document search. Stopwords are removed before search. A message with no content terms returns "no evidence". Card-data requests call the refusing gateway tool, so the attempt is logged. The message text is not echoed or stored.
- **Case memory.** A turn with a `case_id` first calls `case_detail` through the gateway (staff only, case must exist), then writes one row: intent, pseudonymous target ID, tool, outcome. Memory is read only for the caller's own principal and the requested case. There is no message text column.
- **Console.** One HTML page, one script and one stylesheet, no build step. The script writes API values with `textContent` and SVG attributes only. Content-Security-Policy is `default-src 'self'`.

## Trade-offs

- Chat cannot answer free-text questions beyond the routed intents. Document questions go to search and abstain when nothing matches. This is less capable than an LLM agent, but it cannot leak prompts or fail on a model outage.
- Sessions are opaque IDs that an operator issues. A stolen session ID is a stolen login. Production needs an identity provider.
- The HTTP server is single-process and not built for concurrency targets. The load test is not run (see the release notes).
- Chat has no LLM, so the brief's LLM-outage degraded-mode message is not exercised by the chat path. The existing drafting path has its own refusal.

## Evidence

`tests/test_api.py`: 24 tests. They cover session checks, staff-only routes, IDOR refusal, card-data refusal with audit rows, PAN in a message not echoed or stored, the propose bypass, idempotent replay and key conflict, two-approver flow, self-approval refusal, reject reason validation, chat routing, abstention, case memory scope, graph field allow-list, input validation, and the socket transport. A tearDown check runs the masking gate over every response body.
