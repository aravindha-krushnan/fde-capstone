Written for: the project owner and reviewers, to show how the privileged-action approval workflow will be built and checked. Tasks are tracked in [todo.md](./todo.md). Requirements: FR-18 to FR-22 in [requirements.md](./requirements.md). Design: [architecture.md](./architecture.md) (Privileged action). Decision record: [ADR-010](./adr/ADR-010-privileged-action-workflow.md).

# Approval workflow: plan

## Goal

Every high-impact action the copilot proposes goes through one controlled path: propose, validate, approve, execute in a simulator, verify, audit. Nothing runs without a human approval. Nothing is blocked or released by the copilot itself.

## Scope (prototype)

- Action types: `payout_hold` (merchant) and `refund` (transaction, with a value threshold). The brief requires at least two.
- Execution is against a local simulator (`actions/simulator.py`). No money moves and no external system is called. This is declared in the release notes.
- Actors are declared on the command line (`--actor`, `--role`). There is no authentication. This is a prototype limit, recorded in the risk register.

## Rules

| Rule | Where it is enforced |
|---|---|
| A requester must have a role allowed to request. | `workflow.propose` |
| Target must exist. A refund cannot exceed the transaction's refundable amount; currency must match. | `workflow.propose`, `workflow.execute` |
| A merchant already on payout hold cannot be held again. | `workflow.propose`, `workflow.execute` |
| Reason, expected impact and rollback plan are required and must pass the leak gate (no card, account, UPI, phone, email, IFSC or IP). | `models.ProposalIn` |
| The approver role depends on action type and amount. High-value refunds need a senior approver. | `policy.approver_roles` |
| High-impact actions need two approvers. Payout holds are always high impact. Refunds at or above 5,000 INR are high impact. | `policy.required_approvals` |
| The requester cannot approve or reject their own action. | `workflow.approve`, `workflow.reject` |
| The same approver cannot approve twice. | `workflow.approve` (primary key on approvals) |
| Only an `approved` action can execute. Execution is a conditional update, so a second execute is refused. | `workflow.execute` |
| Reversal restores the simulator state and is audited. | `workflow.reverse` |
| The same idempotency key with the same proposal returns the existing action. The same key with a different proposal is refused. | `workflow.propose` |
| The audit log is append-only (triggers refuse UPDATE and DELETE). Every refusal, including unauthorised attempts, is written to it. | `workflow` schema |

## Storage (silver database, same file as the rest)

- `privileged_actions`: one row per action, with status `proposed | approved | rejected | executed | verified | reversed`, the proposal fields, the impact summary and a proposal hash for idempotency.
- `action_approvals`: one row per approver decision. Primary key `(action_id, approver_id)`.
- `action_events`: append-only audit log. Holds the event type, actor ID and role, outcome (`ok` or `refused`), and safe detail (IDs, counts and reason codes only).
- `sim_merchant_controls`, `sim_refunds`: simulator state.

## Refusal rule

A refusal is raised only before any state change. The refusal event is committed, and then the error is raised. So an unauthorised attempt is always visible in the audit log, and a refused action never changes state.

## Checks planned

1. Unit tests for each rule in the table above, on a temporary copy of the seed database.
2. Leak test: a seeded PAN in the reason text is refused, and the value does not appear in the error or the audit log.
3. Audit tests: every refusal writes an event; the audit log rejects UPDATE and DELETE.
4. A CLI walk-through on a copy of the database, saved as evidence.

## Not in this step

- Authentication and entitlement management (production target).
- Card block, account block and representment submission (the brief lists them as examples; two types are enough for the prototype).
- Link to the dispute workflow (the drafting step will call `propose` for a representment later).
- Case status: the `cases` table only allows `open`, so a case is "updated" by its action history, not by a status change.
