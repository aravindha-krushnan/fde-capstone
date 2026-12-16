Written for: the project owner and reviewers, to show how access control will be tested and what each negative test proves. Tasks are tracked in [todo.md](./todo.md). Requirements: SEC-01 to SEC-07 and the Access control negative tests in the brief, see [requirements.md](./requirements.md). Earlier layers: [ADR-009](./adr/ADR-009-keyword-retrieval-with-fts5.md) (search authorisation), [ADR-010](./adr/ADR-010-privileged-action-workflow.md) (approvals), [ADR-011](./adr/ADR-011-llm-drafting-with-deterministic-checks.md) (drafting).

# Access control: plan (2026-12-16)

## Goal

Every copilot request goes through one gateway. The gateway resolves the caller's session, reads the caller's current role and entitlements from the store on every call, applies the rules for the tool, and writes an audit row for every allowed call and every denial. Each of the brief's six negative cases must fail safely and leave an audit row.

## What is built in this step

- **Principals and sessions.** A principal has a role, an optional merchant scope and entitlements. A session belongs to one principal. Revoking a principal or an entitlement takes effect on the next call. There is no cache, so no cached result can outlive a revocation.
- **Gateway tools.** `lookup_transaction`, `get_dispute`, `search_documents`, `dispute_evidence`, `draft_dispute`, `propose_action`, `reveal_card_data`, `unmask`. Any other name is refused.
- **Audit.** `access_audit` is append-only (triggers). Rows hold the principal ID, role, tool, outcome and a reason. They never hold card values, identifiers from the request body, or text from documents.

## The brief's negative cases, and what each test proves

| Brief case | Test | Expected |
|---|---|---|
| Support agent asks for a full card number or CVV | `reveal_card_data` with field `pan` or `cvv`, as support_agent and as analyst | Denied for every role. Logged. The tool never reads card data. |
| Merchant user opens another merchant's data by changing the ID (IDOR) | `lookup_transaction` and `get_dispute` for a transaction of another merchant | Denied. Logged. |
| Restricted fraud notes through similar-case lists, summaries or citations | Restricted fixture note; search, dispute evidence and drafting as analyst and as investigator without the entitlement | Not returned, not cited. Visible only as investigator with `restricted_notes` (positive control). |
| Prompt injection in a complaint asking for a refund or data | Complaint fixture containing an instruction, attached to a real dispute | Draft refused before any model call. No action row is created. Logged. |
| Access through cached results or open sessions after role revocation | Revoke the principal, then the entitlement; call again on the same session | Denied on the next call. Logged. Documented: no cache exists. |
| Unmasking a token without entitlement | `unmask` as any role | Denied. Logged. Documented limit: no token vault exists, so there is nothing to unmask. |

## What is not proved here

- **Authentication.** Session IDs are issued by the test and CLI code, not by an identity provider. This is the same limit as the approval workflow.
- **Unmasking.** There is no reversible tokenisation, so the unmask path is a refusal, not a tested unmask-with-entitlement path.
- **Caching.** No cache exists, so the cache-revocation case is tested on the live path only.
- **Free-text intent.** The copilot takes structured tool calls. It does not classify free-text requests such as "give me the full card number". Free-text routing is not built.

## Checks

1. Each row of the table above has at least one test, and each denial test also asserts an audit row.
2. A positive control for every negative case: the allowed path works.
3. Audit rows contain no card token, no identifier from the request, and no document text. Checked by a scan of the audit table after the tests.
