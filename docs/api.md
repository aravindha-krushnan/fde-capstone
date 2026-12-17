Written for: the UI team and the engineers who connect it to the copilot API.

# Copilot API reference

Base path: `/v1`. Every route except `GET /health` and the console files needs an active session in the
`X-Session-Id` header. Requests and responses are JSON. Bodies are capped at 16 KiB and must be JSON objects.

## Conventions

- **Sessions.** Open one per principal with the gateway (`store.open_session`). A revoked principal gets `403`
  on the next request.
- **Writes need `Idempotency-Key`.** Send 8 to 64 characters (letters, digits, `_`, `-`). A replay with the
  same key and the same request returns the stored response with the header `Idempotency-Replay: true`. The
  same key with a different request returns `422`. A refused write releases the key, so a corrected retry works.
  Keys are scoped to the session and the full request path.
- **Errors.** `400` missing header or body, `401` no session, `403` the gateway refused the request (a fixed
  reason, such as a role or merchant scope), `404` unknown path, `405` wrong method, `409` a request with this
  key is still running, `413` body too large, `415` not JSON, `422` a value failed validation.
  Errors never echo a request value.
- **Access.** Every call goes through the gateway, so every allowed call and every denial is audited.
  Merchant users see only their own merchant. Analysts and investigators are staff. Only `senior_approver`
  can decide an alert-budget proposal.
- **Aggregates.** Operations and feedback summaries return counts only, with no identifiers.

## Existing routes

| Method | Path | Purpose | Key |
|---|---|---|---|
| GET | `/v1/me` | Who the session belongs to | no |
| GET | `/v1/queue?window_hours=48` | Dispute queue in priority order | no |
| GET | `/v1/cases` | List cases | no |
| GET | `/v1/cases/{case_id}` | Case detail: members, entity graph | no |
| GET | `/v1/actions?status=` | List privileged actions | no |
| POST | `/v1/actions` | Propose an action (body must match `idempotency_key`) | yes |
| POST | `/v1/actions/{id}/approve` | Approve | yes |
| POST | `/v1/actions/{id}/reject` | Reject; body `{"reason": "..."}` | yes |
| POST | `/v1/actions/{id}/execute` | Execute an approved action | yes |
| POST | `/v1/actions/{id}/reverse` | Reverse; body `{"reason": "..."}` | yes |
| POST | `/v1/chat` | Copilot chat; body `{"message", "case_id"?}` | yes |
| GET | `/v1/memory?case_id=` | Chat memory for a case | no |
| POST | `/v1/tools/{name}` | Any gateway tool by name (see below) | yes for write tools |

## Resource routes (added for the UI)

Each route calls one gateway tool. The gateway does all checks.

| Method | Path | Gateway tool | Key | Body / query |
|---|---|---|---|---|
| GET | `/v1/transactions/{txn_id}` | `lookup_transaction` | no | |
| GET | `/v1/transactions/{txn_id}/score` | `transaction_score` | no | |
| GET | `/v1/devices/{device_id}/history` | `device_history` | no | |
| GET | `/v1/merchants/risk` | `merchant_risk` | no | |
| GET | `/v1/merchants/{merchant_id}` | `merchant_profile` | no | |
| GET | `/v1/merchants/{merchant_id}/risk` | `merchant_risk` | no | |
| GET | `/v1/disputes/{dispute_id}` | `get_dispute` | no | |
| GET | `/v1/disputes/{dispute_id}/evidence` | `dispute_evidence` | no | |
| POST | `/v1/disputes/{dispute_id}/draft` | `draft_dispute` | yes | Calls the configured model. Needs `LLM_MODEL`. |
| GET | `/v1/search?q=&merchant=&reason_code=&k=` | `search_documents` | no | `k` is a whole number |
| POST | `/v1/cases/{case_id}/review` | `review_case` | yes | Runs the four read-only agents. Decides nothing. |
| POST | `/v1/cases/{case_id}/decision` | `decide_case` | yes | `{"decision": "confirmed_fraud" or "false_positive", "reason": "5 to 300 characters"}`. One decision per case. |
| GET | `/v1/ops/metrics` | `ops_metrics` | no | Alerts, case backlog, dispute win rate, deadlines at risk, model usage and cost |
| POST | `/v1/drift/check` | `model_drift` | no | Records degraded windows (idempotent per window) |
| GET | `/v1/feedback/summary` | `feedback_summary` | no | Label counts and active alert budget |
| GET | `/v1/feedback/proposals` | `list_threshold_candidates` | no | Candidate alert budgets and their status |
| POST | `/v1/feedback/proposals` | `propose_threshold` | yes | Computes a candidate. Returns `insufficient_labels`, `no_improvement`, or `proposed`. |
| POST | `/v1/feedback/proposals/{candidate_id}/decision` | `decide_threshold` | yes | `{"decision": "approve" or "reject", "reason": "..."}`. Senior approver only, never the proposer. |

### Gateway tools reachable through `POST /v1/tools/{name}`

`whoami`, `dispute_queue`, `list_cases`, `case_detail`, `list_actions`, `classify_dispute`,
`device_history`, `reveal_card_data` and `unmask` (audit-only, not keyed). Write tools
(`decide_case`, `review_case`, `propose_threshold`, `decide_threshold`, `draft_dispute`, the four action
decisions) also need `Idempotency-Key`. `propose_action` must go through `POST /v1/actions`.

## Response shapes (summary)

- `GET /v1/feedback/summary`: `decided_cases`, `confirmed_fraud_cases`, `false_positive_cases`,
  `labelled_transactions`, `conflicting_transactions_excluded`, `dispute_outcomes_reported_not_labels`
  (won and lost), `active_alert_budget`, `proposals_awaiting_decision`, `minimum_labelled_cases`.
- `GET /v1/ops/metrics`: `as_of`, `alerts` (`total`, `last_7_days`, `scored`, `alert_share`,
  `alert_budget_active`), `cases` (`total`, `decided`, `backlog`), `disputes` (`open`, `won`, `lost`,
  `win_rate`, `deadlines_at_risk`), `model` (`calls`, `ok_calls`, `input_tokens`, `output_tokens`,
  `cost_usd`, `prices_configured`).
- `POST /v1/feedback/proposals`: `status` is `proposed` (with `candidate_id`, budgets and holdout F1),
  `no_improvement`, `insufficient_labels`, or `insufficient_holdout_positives`.

## Limits the UI should show

- Win rate is `won / (won + lost)` over decided disputes. Undecided disputes are not counted.
- Cost is `null` unless the operator sets `LLM_PRICE_INPUT_PER_MTOK` and `LLM_PRICE_OUTPUT_PER_MTOK`.
  Earlier drafting runs were not metered, so usage history starts at the metering change.
- The active alert budget changes only after an approval. Stored alerts were set at scoring time.
- Fraud labels come only from analyst case decisions. Dispute outcomes are reported, not used as labels.
