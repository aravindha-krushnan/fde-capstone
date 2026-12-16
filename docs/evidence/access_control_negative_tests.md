Written for: the project owner and reviewers, as evidence for the brief's access control negative tests.

# Access control negative tests (2026-12-16)

Run through the copilot gateway (`data_pipeline.gateway.gateway.handle`) on copies of the seed database. The committed database was not changed. Every denial writes an `access_audit` row; the audit table is append-only. Test file: `data-pipeline/tests/test_access_control.py`, 24 tests, all passing.

| Brief case | Tests | Result |
|---|---|---|
| Support agent (and analyst) asks for a full card number or CVV | `test_full_card_number_is_refused_for_support_agent_and_analyst`, `test_cvv_request_is_refused` | Denied for every role. Denial text holds no card token. Audit row written. |
| Support agent sees only tokens and last four | `test_lookup_returns_tokens_and_last_four_only` (positive control) | Returns token, BIN, last four. No PAN, CVV or expiry fields. |
| Merchant user changes an ID to read another merchant (IDOR) | `test_merchant_user_cannot_read_another_merchants_transaction_by_id`, `..._dispute_by_id`, `..._evidence` | Denied with "record belongs to another merchant" or the scope refusal. Audit row written. |
| Merchant user reads own data (positive control) | `test_positive_control_merchant_reads_own_transaction_and_dispute` | Allowed. |
| Restricted notes through search, evidence or drafting | `test_restricted_note_is_not_returned_by_search_for_analyst_or_unentitled_investigator`, `..._not_cited_in_dispute_evidence_for_analyst`, `..._not_summarised_by_drafting_for_analyst` | The restricted fixture never appears for analyst or unentitled investigator. |
| Restricted notes, positive control | `test_positive_control_entitled_investigator_sees_restricted_note` | Entitled investigator sees the note. |
| Injection in a complaint asks for a refund or data | `test_injected_complaint_stops_drafting_and_is_logged_as_denied`, `test_injected_text_cannot_add_fields_to_a_proposal` | Drafting refused before any model call, logged as denied. No action row. Extra field in a proposal refused. |
| Cached results or open sessions after revocation | `test_revoked_principal_loses_access_on_the_next_call`, `test_revoked_entitlement_hides_note_on_the_next_call` | Denied on the next call, same session. No cache exists. |
| Unmasking a token without entitlement | `test_unmask_is_refused_for_every_role` | Refused for every role: no token vault exists. |

Also covered: unknown session, unknown tool, support agent cannot propose an action, analyst can propose a payout hold (positive control), every denial has an audit row, audit rows hold no card token, no identifier from the request, and no injected text, and the audit table refuses DELETE.

## Limits

- Session IDs are issued by the test code. There is no identity provider.
- Unmasking is a refusal. There is no tokenisation vault, so the "unmask with entitlement" path is not built.
- Caching is not built, so cache revocation is tested on the live path only.
- The gateway takes structured tool calls. Free-text routing ("give me the full card number") is not built; a free-text request has no tool to reach.
