# ADR-010: Privileged-action workflow with simulated execution

**Status:** Accepted (2026-12-16). Built and tested with a local simulator. Authentication and real integrations are not built.

## Context

The brief requires that high-impact actions (payout hold, card or account block, refund above a threshold, representment submission) are proposed by the copilot, approved by an authorised person, executed in a simulator, verified, and audited. No account or merchant may be blocked without authorised human approval (FR-18 to FR-22, brief "Privileged actions with human approval"). The copilot must never execute on its own.

## Options considered

1. **Status column on the action row, with approvals and an append-only audit table.** One state machine, enforced in one module. Simple to test; every refusal is a row.
2. **Event sourcing only (derive state from the audit log).** Cleaner audit story, but more code and harder to query for the console.
3. **External workflow engine (Temporal, a BPM tool).** Production-grade, but a new service for a one-week prototype.

## Decision

Option 1. Three tables in the silver database:

- `privileged_actions`: one row per action; status is one of `proposed | approved | rejected | executed | verified | reversed`.
- `action_approvals`: one row per approver decision; primary key `(action_id, approver_id)`, so one approver counts once.
- `action_events`: the audit log. Append-only: triggers refuse UPDATE and DELETE.

Simulator state lives in `sim_merchant_controls` and `sim_refunds`. The workflow reads the simulator back after each execute and reverse. Verification is a comparison with the approved action, not an assumption.

Rules:

- **Authorisation by type and amount.** Payout holds need two approvers from `approver` or `senior_approver`. Refunds below 5,000 INR need one approver. Refunds at or above 5,000 INR need two `senior_approver`s. The threshold is a prototype setting.
- **No self-approval.** The requester cannot approve, reject or reverse their own action, even when they hold the approver role.
- **One decision per approver.**
- **Conditional execution.** Execute runs only from `approved`, in the same transaction as the simulator write.
- **Refusals are audited and change nothing.** A refusal is raised before any state change. Its event is committed, and then the error is raised.
- **Leak gate on proposals.** Reason, expected impact and rollback plan go through the same leak check as the search index. A proposal with a card number is refused, and the audit records only the kind of value found.
- **Idempotency.** The same key with the same proposal returns the existing action. The same key with a different proposal is refused.
- **No double refund.** Refunds are checked against the transaction amount minus refunds already issued, at proposal and again at execution.

## Trade-offs

- **Actors are declared, not authenticated.** `--actor` and `--role` are trusted as given. Any user can claim any role, so the approval controls prove the logic, not identity. Production needs an identity provider and entitlement checks on every call. Recorded as a known limit and a residual risk.
- **Case update is by history, not by status.** The `cases` table only allows status `open`. Changing it means rebuilding the table. An action links to its case and appears in the case's history, but the case status does not change.
- **Two action types.** The brief names four types as examples. Payout hold and refund are enough to meet "at least two". Card block and representment submission are the next additions, and they reuse the same workflow.
- **The simulator is a table.** It proves the state machine and the read-back check. It does not prove integration with a payout system. This is declared as simulated in the release notes.
- **Verification failure is recorded, not hidden.** If the read-back does not match, the action stays `executed`, and a `verification` event with outcome `failed` is written. The current tests do not force this case, because the simulator is written and read in the same transaction. It is therefore a gap to note, not a tested path.

## Revisit if

- Authentication or real entitlements are added: the actor fields become verified identities, and the role checks move to the identity layer.
- A real payout, block or refund integration is added: the simulator is replaced by an adapter, and verification must read from that system.
- Action volume grows: move the audit log to an append-only store with a separate retention policy.
