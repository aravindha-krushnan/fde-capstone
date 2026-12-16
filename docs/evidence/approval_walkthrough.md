Written for: the project owner and reviewers, as evidence that the approval workflow behaves as its plan says.

# Approval workflow walk-through (2026-12-16)

Run on a **copy** of `database/copilot.sqlite3`. The committed database was not changed. Commands use `python -m data_pipeline action`. Actors are declared on the command line (no authentication in the prototype). The merchant is the seed's most active merchant, M-20069. The action ID below is from this run and will differ on a rerun.

| # | Step | Result | Exit |
|---|---|---|---|
| 1 | analyst proposes a payout hold on M-20069, with reason, impact and rollback plan | `proposed`, 0 of 2 approvals | 0 |
| 2 | analyst tries to approve | DENIED: role may not decide on this action type or amount | 3 |
| 3 | approver approves their own action (requester) | DENIED: requester cannot decide on their own action | 3 |
| 4 | execute before approval | REFUSED: action is proposed; only approved actions run | 1 |
| 5 | first approver approves | `proposed`, 1 of 2 approvals | 0 |
| 6 | same approver approves again | REFUSED: this approver has already decided | 1 |
| 7 | second approver (senior) approves | `approved`, 2 of 2 | 0 |
| 8 | execute | `verified`; simulator state matches the approved action | 0 |
| 9 | execute again | REFUSED: action is verified; only approved actions run | 1 |
| 10 | senior approver reverses | `reversed`; simulator hold released | 0 |
| 11 | show the action | Reason, impact, rollback, both approvals, verification, 11 audit events | 0 |
| 12 | proposal with card number 4111 1111 1111 1111 in the reason | REFUSED: reason contains sensitive values: card_number. The number is not printed. | 2 |
| 13 | UPDATE and DELETE on the audit log | REFUSED: audit log is append-only (both) | — |

Audit events for the action, in order (from step 11):

```
event 1: proposed by analyst.ravi -> ok
event 2: approve_refused by analyst.ravi -> refused
event 3: approve_refused by analyst.ravi -> refused
event 4: execute_refused by analyst.ravi -> refused
event 5: approved by approver.one -> ok
event 6: approve_refused by approver.one -> refused
event 7: approved by senior.one -> ok
event 8: executed by analyst.ravi -> ok
event 9: verified by analyst.ravi -> ok
event 10: execute_refused by analyst.ravi -> refused
event 11: reversed by senior.two -> ok
```

Step 12 is blocked before the workflow runs. Its refusal is still recorded as a `propose_refused` event with the kind of value only.

## What this does not show

- Actor identity is declared, not verified. Anyone can claim the approver role.
- The simulator is a table. No payout or refund system was called.
- The verification-failure path is written but not exercised by a test, because the simulator is read in the same transaction it is written in.

Automated tests: `data-pipeline/tests/test_actions.py`, 29 tests, all passing. Full pipeline suite: 245 tests, all passing.
