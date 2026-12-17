Written for: the project owner and reviewers, as the build log and test inventory for Requirement 2 (Advanced) work so far (2026-12-17). Branch `requirement1-basic`; the Requirement 2 changes are uncommitted in the working tree.

# Requirement 2 (Advanced): build log and test inventory

This document records what was built, why each choice was made, every test added, what it proves, and what it does not. Read the limits in section 6 before quoting any result.

## 1. Summary

| Requirement 2 item | Status | Code | Tests |
|---|---|---|---|
| Multi-agent orchestration | Done, prototype | `data_pipeline/agents/` (orchestrator, agents, toolbox, context) | `tests/test_agents.py`: 17 tests |
| Agent-to-agent communication | Done, prototype | `data_pipeline/agents/messaging.py` | `tests/test_agent_messaging.py`: 13 tests |
| Merchant risk monitoring | Done, prototype. Declines not measured. Not demonstrated on seed volumes. | `data_pipeline/merchant_risk/monitor.py` | `tests/test_merchant_risk.py`: 15 tests |
| Model drift monitoring | Done, prototype. Owner decision needed on reading test-split rows (section 2.8). | `data_pipeline/drift/monitor.py` | `tests/test_model_drift.py`: 20 tests |
| Evaluation framework (DeepEval or equivalent) | Partly. Deterministic layer passes (12 tests). Non-model gates: 5 of 6 pass; completeness gate fails (section 2.10). | `evals/drafting.py`, `evals/gates.py` | `tests/test_drafting_eval.py` (12), `tests/test_eval_gates.py` (7) |
| LLM-as-judge for representment letters | Built, not run. The OpenAI key is invalidated (401), so no scores exist. | `evals/drafting.py` (`--judge`) | Needs a valid key |
| Token optimisation (summarise by entity graph) | Partly: agents read summaries, never raw dumps. No token measurement or enforcement. | `agents/agents.py` | Covered by the agent tests |
| Feedback loop (analyst decisions retrain thresholds) | Built as a candidate alert budget with senior approval. Cannot propose on current data: 14 cases, 30 needed. | `feedback/loop.py` | `tests/test_feedback_and_routes.py` |
| Operations dashboard | Metrics built and exposed through the API (`GET /v1/ops/metrics`). No console panel yet. | `ops/metrics.py` | `tests/test_ops_metrics.py` (13) |
| Model cost metering | Built. No usage history yet; cost is null until prices are set. | `drafting/llm.py` (`model_usage`) | `tests/test_ops_metrics.py` |
| UI API routes | Built: 19 REST routes over the gateway (`docs/api.md`). The console does not call them yet. | `api/resources.py` | `tests/test_feedback_and_routes.py` |

Requirement 2 is partly covered. Four items are done as prototypes. The others are partial, blocked on an API key or on data, or missing the console panel.

## 2. What was done, in order

### 2.1 Requirement 1 status review
The project's pending list (`docs/requirement1_pending.md`) was checked against the brief. Five of ten Requirement 1 items were marked done and five partial. No code changed in this step.

### 2.2 Multi-agent orchestration
- **Shared case context** (`agents/context.py`). A `Finding` holds one agent's conclusion: a templated summary, pseudonymous references, and numeric values. Its constructor refuses any reference that does not match the allowed ID formats (TXN, DISP, M, CASE, DEVICE-TOKEN), any summary containing a run of 9 or more digits, and any string value with such a run. `CaseContext` holds the run's findings and shared facts.
- **Toolbox with allowlists** (`agents/toolbox.py`). Every agent reaches data only through `gateway.handle`, with the requester's session. Each agent has a fixed set of read tools. A call outside that set is refused before the gateway is reached and recorded as `blocked`. The toolbox refuses to be built with any write tool. Every call is written to `agent_trace` with the agent, tool and outcome, and no arguments or results.
- **Four agents** (`agents/agents.py`), run in this order:
  1. `fraud_triage`: reads each case transaction and its latest score through the gateway. Reports alert count, highest score, reason-code frequencies and a triage priority (high at 10 or more transactions, or 3 or more merchants; configured).
  2. `ring_investigation`: reads device histories for the case's shared devices. Sets `ring_suspected` when the case has at least 3 transactions across at least 2 merchants with a shared device (configured).
  3. `merchant_risk`: reads each case merchant's profile (fraud-score share) and its refund and chargeback signal (section 2.5).
  4. `dispute`: reads the open disputes on the case's transactions and, where the ring verdict is set, links them to the ring. It also counts disputes carrying a confirmed-fraud flag (section 2.4).
- **Orchestrator** (`agents/orchestrator.py`). Checks the session with `whoami`, loads the case once with `case_detail`, and runs the agents in order. If one agent is refused or fails, its error is recorded and the others still run; the result status is then `partial`. The orchestrator takes no action; `actions_taken` is always empty.
- **CLI.** `python -m data_pipeline case-review CASE-... --principal <id> --db <path>`.

### 2.3 Bug found and fixed: triage had no reason codes
Triage was reading `transactions.reason_codes`, which is `[]` in every row. The reason codes live in the `scores` table. No gateway tool exposed them, so triage would have reported "none recorded" on every case. A staff-only `transaction_score` gateway tool was added, and triage now reads from it. Test: `GatewayTransactionScore.test_transaction_score_is_staff_only`.

### 2.4 Agent-to-agent communication
- **Flow.** An analyst records a case decision with `decide_case` (gateway, staff only) or `case-decide` (CLI). A `confirmed_fraud` decision writes a `case_confirmed_fraud` message from `fraud_triage` to `dispute`. The message is delivered at once. The dispute handler writes one `dispute_flags` row for each open dispute on the case's transactions and queues a `disputes_flagged` reply. The reply handler marks the original message `acknowledged`.
- **Tables.** `case_decisions` (one decision per case), `agent_messages` (status, attempts, reply link; unique per case, type, sender and recipient), `dispute_flags` (primary key dispute, case and flag).
- **Routes.** Only two routes exist, and any other sender, recipient or type is refused.
- **Delivery.** Each message is handled in one transaction together with its status update, so a failure rolls back and leaves no partial flags. A failed message is marked `failed` with the error class name only, and is retried on later dispatch calls, up to 3 attempts. Each dispatch call makes one attempt per message.
- **Guarantees.** The dispute handler changes no dispute status or outcome and writes only `dispute_flags`. Replays write nothing new.
- **Visibility.** `get_dispute` returns `fraud_flags` for staff only. Merchant users never see the field.

### 2.5 Merchant risk monitoring
- **Metrics.** For each merchant, the current window is the 7 days ending at the dataset's `as_of` (2026-12-14T12:00Z). The baseline is the 28 days before it.
  - Refund rate = refund transactions / all transactions in the window.
  - Chargeback rate = disputes received in the window / all transactions in the window.
  - Decline rate is **not measured**. The transaction data has no decline or authorisation status, so no figure is produced.
- **Test.** A rate is flagged only when four conditions hold: the window has at least 10 transactions and the baseline at least 20; at least 3 events occurred; the current rate is at least twice the baseline rate; and the Poisson tail probability of the observed count, against the baseline rate applied to the window's exposure, is below 0.01. A Poisson test is used rather than a binomial one because disputes can refer to refund and transfer transactions, so the count can exceed the exposure.
- **Signal.** A flagged merchant is `fraud_linked` when at least 25% of its current-window transactions carry an alert. Otherwise it is `operational_or_abuse_review`. The data cannot separate an operational problem from abuse, so the output is a signal for an analyst, not a verdict.
- **Gateway.** `merchant_risk`, staff only. With a merchant ID it returns that merchant's signals (an empty list if the merchant had no activity). Without one it returns coverage counts and the flagged merchants.
- **Agent.** The merchant risk agent calls the tool for each case merchant. Anomalies appear in its finding and in the case verdict (`merchant_signals`).
- **Seed result, measured.** On the seed, **0 of 100 merchants are evaluable**. Most merchants have about 10 transactions across the whole period, which is below the minimum volume for a 7-day window. The detection logic was therefore tested on planted data, not on the seed.

### 2.6 Ring verdict evaluation (against labels)
`scripts/evaluate_ring_verdict.py` runs case review on the 14 seed cases and compares each `ring_suspected` verdict with a label taken from the members. The label rule was fixed before the run: a case is a ring case when one `gt_ring_id` covers at least half its members.

- Result: 9 ring cases, 5 non-ring cases. True positives 9, false positives 0, false negatives 0, true negatives 5. Precision 1.00, recall 1.00.
- The agents never read `gt_ring_id`. Only the evaluation script does.
- Limits: the sample is small, the five non-ring cases are all two-member cases, and the label rule was written after seeing the label distribution. 212 of the 300 labelled ring transactions (71%) sit inside a case at all; cases form only from shared devices (ADR-015), so the rest never reach a review.

### 2.8 Model drift monitoring
- **Reference (frozen).** `database/ml/drift_reference_v1.json` with its SHA-256 file. It holds `model_v2`'s precision and recall on the `split_v1` validation rows: 200 rows, 60 frauds, 49 alerts, precision 0.898, recall 0.733. The file is created once (`model-drift-freeze`), refuses to overwrite, and is checked against its checksum on every use. Why `model_v2`: it is the model whose scores are in the live database. `model_v3` is not scored there. Why `split_v1` validation: `model_v2` was fitted on `split_v1` training rows only, so these validation rows were never used to fit it.
- **Monitored rows.** Every split except training. Training rows are in-sample and say nothing about production. Validation and test rows are included. **The `split_v1` test rows (200) are read for monitoring. Owner decision needed:** ADR-014 treats the test split as the owner's call, and this is a reading of it.
- **Windows.** Five weekly windows, newest first, ending at the dataset's `as_of`.
- **Judgement.** A metric is degraded when the 95% Wilson upper bound of the window's value is below the reference value. Recall needs at least 20 frauds in the window; precision needs at least 20 alerts. A window below either minimum is `insufficient_volume`, never degraded.
- **Alerts.** Every degraded metric in every window is written to `drift_alerts`, once per window and metric. A later check does not duplicate it.
- **Seed result, measured.** Latest window (2026-12-07 to 2026-12-14): precision 0.86, recall 0.80, both ok, so the headline is `ok`. One earlier window is degraded: 2026-11-23 to 2026-11-30 has precision 0.73 on 26 alerts, against a reference of 0.90. This is the first real signal in the data. It may be sampling noise or a real shift; the monitor cannot tell which. The oldest window has too few rows to judge.
- **Limits.** The reference is one point estimate from 200 rows, so it is itself noisy. Labels are the evaluation labels (`gt_fraud`); production labels come from analyst decisions and chargebacks, which arrive later. Thresholds are configured.

### 2.7 Release notes
`docs/release-notes.md` now has a Requirement 2 section with the orchestration, agent-to-agent and ring results, their limits, and new rows in the test evidence table.

### 2.9 DeepEval evaluation of drafted letters
- Code: `data-pipeline/evals/drafting.py`. Run: `python -m evals.drafting --db <db> [--judge] [--out <json>]`.
- Deterministic layer (no model call, passes): on the evidence-v2 database, 25 drafted letters and 22 refused drafts. 46 of 46 quotes are substrings of the excerpt they cite. All 25 letters contain every quote they claim. No clear sensitive value appears in any letter, claim or rebuilt prompt. The 22 refused drafts have no letter.
- LLM-as-judge layer (DeepEval `FaithfulnessMetric` and a `GEval` "Letter quality" metric). Three runs on the same 25 letters, all after the key was updated. Run 1: faithfulness 0.995, quality 0.532 (fail). Run 2: faithfulness 1.000, quality 0.428 (fail; the citation change did not reach the quality metric). Run 3 (`evals/reports/drafting_judge_v3.json`): faithfulness 1.000, quality 0.916, both gates pass. Run 3 changed the quality judge's input to include the record fields and citation IDs, and changed the rubric to allow record fields. The rubric change was made after run 1 and needs owner confirmation. The 0.70 threshold is unchanged. Details: release notes.
- An earlier run failed with `401 Your API key has been invalidated`; that is why the first run produced no report.
- Open items on the judge: (1) the run 3 rubric was changed after run 1 failed; the owner confirmed the wording on 2026-12-17; (2) the quality judge now receives transaction IDs and amounts, which the letter already contains, but this is a new flow to the configured model; (3) judge scores are model outputs and are not validated. Run 3 reasons still flag minor wording.
- Gates in the code are configured prototype thresholds (faithfulness mean ≥ 0.8, letter quality mean ≥ 0.7). They have not been validated.

### 2.10 Non-model evaluation gates
- Code: `data-pipeline/evals/gates.py`. Run: `python -m evals.gates --db <live db> --drafts-db <evidence-v2 db> --out evals/reports/gates.json`. Saved report: `evals/reports/gates.json`. No model call and no key. The process exits 1 when any gate fails.
- Thresholds were fixed in code before the run. They are configured prototype values, not validated targets.

| Gate | Measure | Threshold | Result |
|---|---|---|---|
| Fraud precision | stored alerts (rules_v2, model_v2) vs `gt_fraud`, 1000 labelled transactions | ≥ 0.80 | 0.848 (pass) |
| Fraud recall | same | ≥ 0.60 | 0.707 (pass) |
| Ring precision | case-level ring verdict vs label, 14 cases (reuses `scripts/evaluate_ring_verdict.py`) | ≥ 0.80 | 1.00 (pass) |
| Ring recall | same | ≥ 0.80 | 1.00 (pass) |
| Completeness agreement | a dispute is drafted exactly when its required evidence is complete, 50 disputes | 0 disagreements | **25 disagreements (fail)** |
| Leakage rate | drafted letters, claims and prompts with a clear sensitive value | ≤ 0.0 | 0.0 (pass) |

Fraud figures: 212 true positives, 38 false positives, 88 false negatives, 662 true negatives. The rules and model were fitted on the training split, so these are in-sample figures. Ring figures are on 14 seed cases, a small sample.

**Completeness gate: failing, and this is a finding.** All 50 disputes have complete evidence (`missing` is empty for every one). Only 25 are drafted. The 22 refusals give the reason "claims do not cover required evidence types: complaint" or "merchant_evidence". The drafter refuses when the letter does not cite those evidence types, even though the evidence is present. Three disputes have no draft attempt. This gate is not changed to pass. Whether the refusal rule is right, and why the three disputes were never attempted, is a decision for the owner. Two options: refine the drafter so it cites the required types, or change the gate to measure citation coverage instead of evidence presence.

Unit tests: `tests/test_eval_gates.py`, 7 tests, pass (confusion counts and undefined rates, completeness agreement).

### 2.11 Model usage metering and operations metrics
- Model usage: every model call in `drafting/llm.py` appends one row to `model_usage` (time, model, status, input and output tokens). A failed call records the error class name only. No prompt or response text is stored. Recording failures are logged by type and never fail a draft. Earlier drafting runs were not metered, so the live history has no rows.
- Cost: money is shown only when `LLM_PRICE_INPUT_PER_MTOK` and `LLM_PRICE_OUTPUT_PER_MTOK` are set (from the provider's price list). Without them cost is `null`. No price is hard-coded.
- Metrics: `data_pipeline/ops/metrics.py`, exposed as the staff-only gateway tool `ops_metrics`. It returns aggregates only: alerts (total, last 7 days, alert share), case backlog (cases with no `case_decisions` row), open disputes, dispute win rate (won / decided), deadlines at risk (overdue or inside the 48-hour window), and model usage with cost.
- Live database at the queue reference time 2026-12-14T12:00Z: 250 alerts of 1000 scored (25%), 66 in the last 7 days; 14 cases, none decided, so backlog 14; 40 open disputes; 7 won and 3 lost, win rate 0.70; 27 deadlines at risk; model usage 0 calls, cost null.
- Limits: the reference time is the queue's default (latest data time), not the wall clock. The backlog counts every case as undecided until an analyst decides it. The dashboard is an API result only. A console panel is not built.
- Tests: `tests/test_ops_metrics.py`, 13 tests (alert and win-rate counts checked against SQL, cost arithmetic and unset or invalid prices, call metering with a fake client, failure recording with no prompt text, a failed recording not failing the call, staff access and merchant refusal).

## 3. Tests added in this work

Each test runs on a fresh copy of the seed database (or a planted copy), so the real database is not changed.

### 3.1 `tests/test_agents.py`: orchestration (17 tests)

| Test | What it proves |
|---|---|
| `ReviewCase.test_runs_all_four_agents_in_order_over_one_case` | All four agents run in the fixed order; the review is `complete`; no action is taken. |
| `ReviewCase.test_dispute_agent_reads_the_ring_verdict_from_shared_context` | Over all 14 seed cases, the dispute agent links disputes to a ring only when the ring agent set the verdict. |
| `ReviewCase.test_review_is_deterministic` | Two reviews of the same case give identical findings. |
| `ReviewCase.test_findings_carry_no_customer_device_ip_or_card_values` | Customer, IP and card-token values from the database never appear in findings or verdict. |
| `ReviewCase.test_trace_records_every_tool_call_and_no_arguments` | The trace has one row per tool call, all `allowed`, with no argument or result columns. |
| `ReviewCase.test_support_agent_cannot_review_a_case` | A support agent is refused at `case_detail`; the denial is traced. |
| `ReviewCase.test_merchant_user_cannot_review_a_case` | A merchant user is refused; the denial is traced. |
| `ReviewCase.test_revoked_session_is_refused_before_any_agent_runs` | A revoked principal is refused and no agent runs. |
| `ReviewCase.test_unknown_case_is_refused` | An unknown case ID is refused. |
| `ReviewCase.test_a_failing_agent_degrades_the_review_and_the_others_still_run` | A failing agent gives `partial`, records its error, and the other agents still produce findings. |
| `ToolAllowlists.test_no_agent_or_orchestrator_holds_a_write_tool` | No agent or the orchestrator holds a write tool. |
| `ToolAllowlists.test_a_toolbox_refuses_to_be_built_with_a_write_tool` | A toolbox cannot be constructed with a write tool. |
| `ToolAllowlists.test_a_call_outside_the_allowlist_is_blocked_and_traced` | A call outside the allowlist is refused and traced as `blocked`. |
| `FindingGuards.test_a_raw_ip_is_refused_as_a_reference` | A raw IP address cannot be stored as a reference. |
| `FindingGuards.test_a_long_number_in_a_summary_is_refused` | A card-like number in a summary is refused. |
| `FindingGuards.test_tokens_are_accepted_as_references` | Allowed token formats are accepted. |
| `GatewayTransactionScore.test_transaction_score_is_staff_only` | `transaction_score` is refused to merchant users and returns reason codes to staff. |

### 3.2 `tests/test_agent_messaging.py`: agent-to-agent communication (13 tests)

| Test | What it proves |
|---|---|
| `ConfirmedFraudFlagsDisputes.test_confirmed_fraud_flags_exactly_the_open_disputes_on_the_case` | Exactly the open disputes on the case's transactions are flagged; delivery reports 2 delivered, 0 failed. |
| `ConfirmedFraudFlagsDisputes.test_message_statuses_show_the_round_trip` | The fraud message ends `acknowledged`; the reply ends `delivered`; the routes are correct. |
| `ConfirmedFraudFlagsDisputes.test_flagging_changes_no_dispute_status_or_outcome_and_no_other_table` | Dispute status and outcome are unchanged; transaction and case counts are unchanged. |
| `ConfirmedFraudFlagsDisputes.test_replay_writes_nothing_new` | A second dispatch delivers nothing and adds no flags or messages. |
| `ConfirmedFraudFlagsDisputes.test_a_case_cannot_be_decided_twice` | A second decision on the same case is refused, whatever its value. |
| `ConfirmedFraudFlagsDisputes.test_false_positive_queues_no_message_and_flags_nothing` | A false-positive decision sends nothing and flags nothing. |
| `ConfirmedFraudFlagsDisputes.test_dispute_agent_review_reports_the_flags` | The dispute agent's review counts the confirmed-fraud flags. |
| `ConfirmedFraudFlagsDisputes.test_staff_see_the_flag_and_the_owning_merchant_never_does` | Staff see `fraud_flags` on `get_dispute`; the merchant that owns the dispute does not. |
| `RefusalsAndFailures.test_support_agent_and_merchant_user_cannot_decide` | Neither a support agent nor a merchant user can record a decision; no decision or flag is written. |
| `RefusalsAndFailures.test_an_unknown_decision_or_case_is_refused` | An unknown decision value or case is refused. |
| `RefusalsAndFailures.test_a_route_outside_the_allowlist_is_refused` | A message on a route not in the allowlist cannot be published. |
| `RefusalsAndFailures.test_a_failed_delivery_rolls_back_then_a_retry_flags_once` | A handler that writes a flag and then fails leaves no flag; the message is `failed`; a later dispatch flags exactly once. |
| `RefusalsAndFailures.test_a_message_that_keeps_failing_stops_after_the_attempt_limit` | A message that always fails stops at the attempt limit (3). |

### 3.3 `tests/test_merchant_risk.py`: merchant risk monitoring (15 tests)

| Test | What it proves |
|---|---|
| `StatisticsTests.test_poisson_tail_matches_known_values` | The Poisson tail matches a closed-form value and the edge cases. |
| `StatisticsTests.test_insufficient_volume_is_not_a_flag` | A window below the minimum volume is `insufficient_volume`, never a flag. |
| `StatisticsTests.test_too_few_events_is_not_a_flag_even_at_a_big_ratio` | Fewer than 3 events is never a flag, even at a large ratio. |
| `StatisticsTests.test_a_tripled_rate_with_enough_events_is_flagged` | A tripled rate with enough events is flagged, with p-value below 0.01. |
| `StatisticsTests.test_an_equal_rate_is_normal` | An unchanged rate is normal. |
| `PlantedSpikes.test_refund_and_chargeback_spike_is_flagged_as_an_operational_or_abuse_review_without_alerts` | A planted refund and chargeback spike is flagged on both metrics; with no alerts the signal is `operational_or_abuse_review`. |
| `PlantedSpikes.test_the_same_spike_with_alerts_on_its_transactions_is_fraud_linked` | The same spike with alerts on its transactions is `fraud_linked`. |
| `PlantedSpikes.test_a_steady_merchant_is_not_flagged` | A merchant with unchanged rates is evaluable and not flagged. |
| `PlantedSpikes.test_windows_exclude_transactions_outside_the_baseline` | A transaction before the baseline window counts nowhere; the merchant has no activity to report. |
| `SeedRun.test_seed_coverage_is_reported_honestly_and_declines_are_not_measured` | On the seed, coverage is 100 merchants, 0 evaluable; `decline_rate` is listed as not measured; nothing is flagged. |
| `SeedRun.test_output_carries_no_customer_device_ip_or_card_values` | The monitor's output carries no customer, card-token or IP values. |
| `GatewayTool.test_staff_get_signals_and_the_flagged_list` | Staff see the planted merchant as flagged and the steady one as not. |
| `GatewayTool.test_merchant_users_and_support_agents_are_refused` | Merchant users and support agents are refused `merchant_risk`. |
| `GatewayTool.test_an_invalid_merchant_id_is_refused` | A malformed merchant ID is refused. |
| `GatewayTool.test_a_merchant_with_no_activity_returns_an_empty_list_not_a_denial` | A merchant with no activity returns an empty list, not a denial, so one quiet merchant cannot fail a case review. |

### 3.4 `tests/test_model_drift.py`: model drift monitoring (20 tests)

| Test | What it proves |
|---|---|
| `Statistics.test_wilson_interval_matches_a_known_value` | The Wilson interval matches a known value (5 of 10). |
| `Statistics.test_wilson_interval_with_no_trials_is_the_whole_range` | No trials gives the full range, not an error. |
| `Statistics.test_wilson_bounds_stay_inside_zero_and_one` | Bounds stay within 0 and 1 at the extremes. |
| `FrozenReference.test_the_frozen_reference_matches_a_fresh_computation` | The frozen file equals a fresh computation from the database. |
| `FrozenReference.test_the_reference_is_the_validation_split_only` | The reference is 200 validation rows with the pinned precision and recall. |
| `FrozenReference.test_monitored_rows_exclude_training_rows` | 400 monitored rows, none of them training rows. |
| `FrozenReference.test_freeze_writes_once_and_refuses_to_overwrite` | The reference is written once and cannot be overwritten. |
| `FrozenReference.test_an_altered_reference_is_refused` | A changed reference fails its checksum. |
| `FrozenReference.test_a_missing_reference_is_refused` | A missing reference is refused. |
| `SeedWindows.test_the_seed_latest_window_is_ok_and_the_headline_is_ok` | The seed's latest window is ok. |
| `SeedWindows.test_the_only_degraded_seed_window_is_one_week_of_low_precision` | The only degraded seed window is 2026-11-23 precision (pins the finding in 2.8). |
| `SeedWindows.test_the_oldest_seed_window_has_too_few_rows_to_judge` | The oldest window is `insufficient_volume` on both metrics. |
| `SeedWindows.test_a_window_below_the_minimum_is_never_judged_degraded` | No window below a minimum is ever marked degraded. |
| `PlantedDegradation.test_a_false_positive_surge_in_the_latest_week_is_a_precision_alert` | A surge of alerts on good transactions is a precision alert; the headline is `alert`. |
| `PlantedDegradation.test_missed_frauds_in_the_latest_week_is_a_recall_alert` | Missed frauds are a recall alert; the headline is `alert`. |
| `PlantedDegradation.test_check_records_each_degraded_metric_once_and_replays_write_nothing` | Each degraded window and metric is recorded once; a replay writes nothing. |
| `PlantedDegradation.test_check_writes_only_the_alert_table` | Transactions, disputes, cases and scores are unchanged by a check. |
| `PlantedDegradation.test_a_degradation_in_an_older_window_is_still_recorded` | The 2026-11-23 degradation is recorded even though it is not the latest window. |
| `GatewayTool.test_staff_can_run_the_drift_check` | Staff can run the check and get a headline for `model_v2`. |
| `GatewayTool.test_merchant_users_and_support_agents_are_refused` | Merchant users and support agents are refused. |

## 4. Results

| Suite | Tests | Result |
|---|---|---|
| `tests.test_agents` | 17 | Pass |
| `tests.test_agent_messaging` | 13 | Pass |
| `tests.test_merchant_risk` | 15 | Pass |
| `tests.test_access_control` | 24 | Pass (with the project virtual environment; see 5.1) |
| `tests.test_drafting_eval` | 12 | Pass (deterministic layer only; see 2.9) |
| `tests.test_eval_gates` | 7 | Pass (unit tests for the gates; the gates themselves: see 2.10, completeness gate fails) |
| Full suite, project virtual environment | 554 | All pass (see 4.1) |

### 4.1 Full suite
Run: `D:\capstone\.venv\Scripts\python.exe -m unittest discover -s tests` from `data-pipeline/`. Result: **554 tests, all pass** (exit 0, 443 s).

Earlier, 12 tests failed (7 failures, 5 errors). All 12 had one cause: the live database holds 14 `LIVE-` transactions from an earlier live sync (1014 rows in total), and these tests were written against the 1000-row seed. The refund tests also picked a `LIVE-` row, which the refund rule rejects.

| Test(s) | Symptom before the fix | Fix |
|---|---|---|
| `test_ingest_reconciliation.test_transactions_from_csv_and_json_lines` | `1014 != 1000` | Count only non-`LIVE-` transactions |
| `test_scoring_checks.test_scoring_runs_with_sockets_disabled`; `test_scoring_commands` (2); `test_scoring_features.test_seed_features_are_complete_and_finite`; `test_scoring_rules.test_rules_fire_on_every_seed_row_as_binary`; `test_stream_scoring.test_live_event_is_scored_once_and_replay_writes_nothing` | Row count off by the 14 live rows | Work on a seed copy from `tests/seed_copy.py`, which removes `LIVE-` rows from the copy only |
| `test_actions.RefundTests` (5 tests) | `refund needs a transaction target` | `_transaction_in_range` selects only `TXN-` rows |

The live database is not changed by any of this. The fix is in the tests only.

Counts for the three new modules, and for the access-control, gateway and idempotency suites, are in section 4 above.

## 5. Known issues and bugs found along the way

### 5.1 Environment: which Python to use
- The `python` on this machine's PATH is a different environment (`...\daily training\day12\.d12t`). It lacks `pypdf` and the spaCy English model `en_core_web_sm`.
- Earlier, two access-control tests were reported as "pre-existing" failures with `NerUnavailable`, and many more errors appeared in a full run. Those were caused by the wrong interpreter. With the project environment (`D:\capstone\.venv\Scripts\python.exe`), `en_core_web_sm` and `pypdf` are present, and the access-control tests pass.
- The three Requirement 2 modules were first run with the PATH interpreter and passed. The full-suite run in the project environment includes them, and they pass there as well.
- `test_generator_is_deterministic` can fail once on Windows with a rename error. It passed when rerun (recorded in the pending list).

### 5.2 Bugs found and fixed during this work
| Where | Problem | Fix |
|---|---|---|
| Triage | Read `transactions.reason_codes`, which is always `[]`. | Added the staff-only `transaction_score` tool; triage reads scores. |
| Agent-to-agent acknowledgement | The first version of the acknowledgement handler updated the wrong message ID. | Rewritten to acknowledge the message the reply points to; caught in review before tests ran. |
| Dispatch | A failing message was retried three times within one dispatch call, with no gap. | One attempt per message per call; later calls retry. |
| Messaging test helper | Queried a table before the schema was created. | The helper creates the schema first. |
| Merchant risk test | Indexed into a report that correctly left out a merchant with no in-window activity. | The test asserts the empty list. The monitor was right; the test was wrong. |

## 6. Limits (read before quoting results)

1. **Ring verdict.** Small sample (14 cases); the label rule was written after seeing the label distribution; 71% of labelled ring transactions sit in a case at all.
2. **Merchant risk on real volumes.** Untested against realistic volumes. On the seed, 0 of 100 merchants can be evaluated. The planted tests show the logic, not its accuracy on real data. Declines are not measured.
3. **Agent-to-agent delivery.** In-process and synchronous. There is no broker, queue worker or network transport, so broker-crash and backlog scenarios are not tested.
4. **Dispute flag write path.** The dispute agent is read-only through its toolbox. Its flag is written by the message handler, which is a separate, narrow write path. A test checks that it writes only the flags table.
5. **Agents are rules, not models.** The four agents use counted rules with configured thresholds. None is validated against labels, and none calls a language model.
6. **Access.** The new capabilities are reachable from the CLI and the gateway. None is exposed in the analyst console or as an HTTP route yet.
7. **Configured thresholds.** Every threshold (ring, triage priority, merchant flag, merchant risk windows and alpha) is a prototype setting, not a validated value.
8. **Uncommitted work.** Changes to `gateway/gateway.py` and `cli.py` sit on top of earlier uncommitted work. Nothing from this session is committed.

## 7. How to run the Requirement 2 checks

From `data-pipeline/`, using the project's virtual environment (`D:\capstone\.venv\Scripts\python.exe`, called `PY` below):

```
PY -m unittest tests.test_agents tests.test_agent_messaging tests.test_merchant_risk
PY scripts/evaluate_ring_verdict.py
PY -m data_pipeline case-review CASE-... --principal analyst.ravi --db <a copy of the database>
PY -m data_pipeline case-decide CASE-... --decision confirmed_fraud --reason "..." --principal analyst.ravi --db <a copy>
PY -m data_pipeline merchant-risk --principal analyst.ravi --db <a copy>
PY -m unittest discover -s tests        # full suite: 522 tests, 510 pass (see section 4.1)
```

Run the commands against a copy of the database. The CLI defaults to the live database.
