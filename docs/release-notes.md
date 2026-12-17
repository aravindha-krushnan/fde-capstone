Written for: the project owner, reviewers and the client's engineering team, as the release notes for the Requirement 1 (Basic) prototype (2026-12-16).

# Release notes: Requirement 1 (Basic) prototype

This is a learning-scale prototype on synthetic data. It is not production software. Stubs and simulators are named below.

## What is in this release

| Requirement 1 item | Status | What it does | How to verify |
|---|---|---|---|
| R1 Multi-source ingestion | Done for the seed | Transactions (CSV, JSON), chargebacks (CSV, XML), device logs (JSON lines), complaints (text, EML), policy and evidence PDFs, and images through local OCR (Tesseract) | `python -m data_pipeline build --seed-dir ..\seed_data\seed-small --db ..\database\copilot-ocr-tesseract.sqlite3 --no-sync --ocr tesseract`; expect 57 loaded, 0 quarantined. `python scripts\tesseract_png_check.py`; expect 5 of 5 `ok`. |
| R2 Fraud scoring, rules and ML, reason codes | Done for the pre-registered scope | Logistic regression on 15 features (`model_v3` on split_v2). No active rules. Every score has at least one reason code. Streaming applies rules when they are active. | `python -m data_pipeline rules --scoring v3 --check`; `model --scoring v3 --check`; `score --scoring v3`. |
| R3 Correlation into cases | Done, device links only | Cases are formed from shared devices (`links_v1`). The graph stores all five entity types. | `python -m data_pipeline correlate`; see ADR-015 and ADR-008. |
| R4 Dispute copilot | Partial | Reason codes are classified. Evidence is assembled against `REQUIRED_EVIDENCE` (approved). Cited letters are drafted. When evidence is missing, the copilot says so. | `python -m data_pipeline dispute-evidence DISP-0000024`; `python -m data_pipeline draft --help`. Classifier results: `docs/evidence/w4_classifier_accuracy.md`. |
| R5 Hybrid search | Done with a stand-in | Keyword search (FTS5) plus a local hashed-trigram index. Keyword fallback when the vector side fails. Metadata filters. | `python -m data_pipeline search "..."`; `tests/test_hybrid_search.py`. |
| R6 Deadlines and priority queue | Done, configured rule | Tiers: overdue; in the 48-hour window with no evidence; in the window with evidence; later. The copilot and the queue give the same at-risk count. | `tests/test_gold_dispute_queue.py`; the console's dispute queue (`python -m data_pipeline.api serve`). |
| R7 Masking and tokenisation | Partial | PAN tokenised; subnet-aware tokens; phones, UPI, IFSC, account numbers and IPs masked. Customer names masked for the known pool and for greetings and sign-offs. Names in running prose outside the pool are NOT masked. | Leak checks at prompts, index and logs (`tests/test_name_masking.py`, `tests/test_search_masking.py`). Gap recorded as R-W1-01. |
| R8 Tool-calling | Done | 20 gateway tools, including `device_history` (staff only) and `merchant_profile` (a merchant sees only its own merchant, without fraud counts). | `tests/test_gateway_profile_tools.py`; `tests/test_access_control.py`. |
| R9 Memory and sessions scoped to a case | Done | Chat memory per case and per session. | `tests/test_api.py`. |
| R10 APIs with validation and idempotency; console | Done | Input validation; idempotency keys on decision routes, chat and `draft_dispute`. Analyst console: case queue, graph, dispute workbench, approval queue, chat. | `tests/test_idempotency_decisions.py`; console at `python -m data_pipeline.api serve`. |

## Requirement 2 (Advanced): what is in this release so far

| Requirement 2 item | Status | What it does | How to verify |
|---|---|---|---|
| Multi-agent orchestration | Done, prototype | One orchestrator runs four read-only agents (fraud triage, ring investigation, merchant risk, dispute) over one shared case context. Each agent has an allowlist of gateway tools. Every call is written to `agent_trace`. A failing agent gives a `partial` result; the others still run. | `python -m data_pipeline case-review CASE-... --principal analyst.ravi --db <copy of the database>`; `tests/test_agents.py` (17 tests). |
| Agent-to-agent communication | Done, prototype | An analyst's confirmed-fraud decision on a case sends a message from the fraud agent to the dispute agent. The dispute agent flags every open dispute on the case's transactions (`dispute_flags`) and replies; the fraud agent marks the message acknowledged. Replays write nothing new. A failed delivery is rolled back and retried on the next dispatch, up to 3 attempts. No dispute status or outcome is changed. | `python -m data_pipeline case-decide CASE-... --decision confirmed_fraud --reason "..." --principal analyst.ravi --db <copy>`, then `get_dispute` shows `fraud_flags` for staff; `tests/test_agent_messaging.py` (13 tests). |

| Merchant risk monitoring | Done, prototype. Declines not measured. Not shown on seed volumes. | Refund rate and chargeback rate per merchant, against the merchant's own 28-day baseline, using a Poisson tail test. A flag is `fraud_linked` when at least 25% of the window's transactions carry an alert, otherwise `operational_or_abuse_review`. Staff only, through `merchant_risk`. | `python -m data_pipeline merchant-risk --principal analyst.ravi --db <copy>`; `tests/test_merchant_risk.py` (15 tests). |

| Model drift monitoring | Done, prototype. Owner decision needed on reading the test-split rows for monitoring. | Precision and recall of `model_v2` against a frozen validation reference (SHA-256 checked), in five weekly windows. A metric is degraded when the Wilson upper bound of the window is below the reference. Each degraded window is recorded in `drift_alerts`. Staff only, through `model_drift`. | `python -m data_pipeline model-drift-freeze --db <copy>` (once); `python -m data_pipeline model-drift --principal analyst.ravi --db <copy>`; `tests/test_model_drift.py` (20 tests). |

| Operations metrics | Done, prototype. API only; no console panel yet. | Alerts (total, last 7 days, alert share, active budget), case backlog, open disputes, dispute win rate (won / decided), deadlines at risk, and model usage with cost. Aggregates only; staff only, through `ops_metrics` and `GET /v1/ops/metrics`. | `tests/test_ops_metrics.py` (13 tests); `docs/api.md`. |
| Model usage metering | Done, prototype. Cost is null until prices are set. | Each model call appends a `model_usage` row: time, model, status (`ok` or the error class name), input and output tokens. No prompt or response text is stored. Cost appears only when `LLM_PRICE_INPUT_PER_MTOK` and `LLM_PRICE_OUTPUT_PER_MTOK` are set. Earlier drafting runs were not metered. | `tests/test_ops_metrics.py` (metering and cost tests). |
| Feedback loop (candidate alert budget) | Done, prototype. Cannot propose on current data. | Analyst case decisions label every member of the case. The loop proposes one candidate: a new alert budget (share of top-scored transactions flagged). A proposal needs 30 decided cases, at least 5 held-out positives, and a higher held-out F1 than the current budget. A senior approver other than the proposer must approve; approval sets the budget. The rules, model, frozen drift reference and stored scores do not change. Dispute won or lost is reported and is not a fraud label. | `feedback/loop.py`; `tests/test_feedback_and_routes.py` (22 tests with the route tests). |
| UI API routes | Done, prototype. The console does not call them yet. | 19 REST routes, each calling one gateway tool. Writes need `Idempotency-Key`. Covers transactions, devices, merchants, disputes, search, case review and decision, ops metrics, drift check, and the feedback loop. | `docs/api.md`; `api/resources.py`; `tests/test_feedback_and_routes.py`. |
| Evaluation framework (DeepEval) | Partly. Deterministic layer passes. Judge run: see the judge section below. | `evals/drafting.py`: every quote is a substring of its cited excerpt, no sensitive value in any letter, claim or prompt, and refused drafts carry no letter. An optional DeepEval judge (faithfulness and letter quality) runs with `--judge`. | `tests/test_drafting_eval.py` (12 tests). |
| Non-model evaluation gates | Partly: 5 of 6 pass. Completeness fails. | `evals/gates.py`: fraud precision and recall, ring precision and recall, evidence-completeness agreement, leakage rate. Saved report: `evals/reports/gates.json`. | `tests/test_eval_gates.py` (7 tests). |

**Model drift limits (read before quoting it):**

1. **Seed result.** The latest week is ok. One earlier week (2026-11-23 to 2026-11-30) has precision 0.73 on 26 alerts, flagged against a reference of 0.90. The monitor cannot say whether that is noise or a real shift.
2. **Test-split rows are read for monitoring.** This needs the owner's decision (ADR-014 treats the test split that way).
3. **Labels are evaluation labels.** Production labels come from analyst decisions and chargebacks, which arrive later.
4. **The reference is one noisy estimate** from 200 validation rows.

**Merchant risk limits (read before quoting it):**

1. **Declines are not measured.** The transaction data has no decline or authorisation status, so no decline figure exists.
2. **The seed cannot show a detection.** On the seed, 0 of 100 merchants have enough transactions in a 7-day window to be evaluated. The tests use planted spikes. Accuracy on real volumes is untested.
3. **The output is a signal, not a verdict.** The data cannot separate an operational problem from abuse.

**Agent-to-agent limits (read before quoting it):**

1. **Delivery is in-process and synchronous.** Messages live in an `agent_messages` table and are dispatched in the same call as the decision. There is no broker, no queue worker and no network transport. The brief's broker-crash scenario is not tested.
2. **The dispute agent's flag is a write outside its toolbox.** The agents are read-only by design, so the flag is written by the message handler, not by a tool call. The handler writes only `dispute_flags`, and a test checks that disputes, transactions and cases are unchanged afterwards.
3. **Confirmed fraud is recorded by an analyst, not inferred.** The decision is free text (reason, up to 300 characters) and is stored in `case_decisions`. It is not copied into messages or logs.
4. **Only confirmed fraud sends a message.** A false-positive decision is recorded and sends nothing. The dispute agent does not raise priority or start a refund or representment; those still need the approval workflow.
5. **Flags are read by the dispute agent only for disputes it can see.** The review checks at most 20 disputes one by one.

**Ring verdict against the ground-truth labels (case level, 14 seed cases).** The verdict comes from `ring_investigation`. The labels are used for evaluation only; the agents never read `gt_ring_id`. Script: `data-pipeline/scripts/evaluate_ring_verdict.py`.

- Label rule (fixed before the run): a case is a ring case when one `gt_ring_id` covers at least half of its members.
- Result: 9 ring cases, 5 non-ring cases. True positives 9, false positives 0, false negatives 0, true negatives 5. Precision 1.00, recall 1.00.
- The verdict rule is a configured heuristic: at least 3 linked transactions, across at least 2 merchants, with a shared device. Its thresholds were not fitted to the labels, but the label distribution was seen before the evaluation rule was written, so this is not a clean held-out test.

**Limits of the ring result (read before quoting it):**

1. **Small sample.** Fourteen cases. The five non-ring cases are all two-member cases, so the three-member threshold is the only check that separates them. A two-member ring has not been tested.
2. **Most labelled ring transactions never reach a review.** Only 212 of the 300 labelled ring transactions (71%) sit inside a case. Cases are formed from shared devices alone (ADR-015). Ring members linked only by IP, card range or customer are not seen by the agents. This is a correlation-policy limit, and it caps the recall the agents can reach.
3. **Case-level only.** This measures whether a case is called a ring. It does not measure transaction-level ring detection, which the brief also asks for.

**Feedback loop and metrics limits (read before quoting them):**

1. **The loop cannot propose on current data.** The system has 14 cases. The minimum is 30 decided cases, so no candidate budget can be produced until analysts have decided more cases.
2. **Labels are biased.** Analysts decide the cases the current alerts selected, so the labelled set favours flagged transactions.
3. **Only the alert budget can change.** The loop does not retrain the model or change rules. Approval changes the budget used for new ranking. Stored alerts keep their scoring-time values.
4. **Early probe is circular.** A probe that labelled cases from ground-truth fraud flags gave a holdout F1 of 1.0, so no candidate could beat the current budget. That shows the pipeline runs, not that it learns.
5. **Win rate is over decided disputes only.** Undecided disputes are not counted.
6. **Cost is null by default.** It needs the two price variables. No price is hard-coded.

**LLM-as-judge on the 25 drafted letters (run 2026-12-17, model `gpt-6-luna` from `LLM_MODEL`).**

| Gate | Result | Threshold | Status |
|---|---|---|---|
Three judge runs on the same 25 letters, in order:

| Run | Judge input and rubric | Faithfulness (gate 0.80) | Letter quality (gate 0.70) |
|---|---|---|---|
| 1 | Original. Excerpts without citation IDs; rubric allowed quotes only | 0.995 | 0.532 (fail) |
| 2 | Citation IDs added to the faithfulness context only. Quality judge did not see them. Rubric unchanged | 1.000 | 0.428 (fail) |
| 3 | Quality judge input adds the record fields (dispute, reason code, transaction, amount, currency, due date) and the citation IDs. Rubric allows record fields and still penalises invented facts | 1.000 | 0.916 (pass; all 25 at or above 0.70) |

Result: **both judge gates pass on run 3** (`evals/reports/drafting_judge_v3.json`).

What changed between run 1 and run 3, and why it matters:
1. **The judge could not see the citation IDs or the record fields.** The letter cites IDs and states the amount and deadline, so run 1 marked correct content as unsupported. This was a harness gap, fixed in run 3.
2. **The rubric was changed after run 1 showed the failure.** Run 1's rubric allowed only quotes. The letter is composed from record fields by design (`compose_letter`), so run 3's rubric allows them. This is a judgement about what a letter may state. The owner confirmed the run 3 wording on 2026-12-17 (the wording in `QUALITY_CRITERIA`, `evals/drafting.py`). The threshold (0.70) was not changed.
3. **Judge scores are model outputs and are not validated.** Reasons are kept in each report. Run 3's reasons still flag minor wording, such as calling a citation "customer evidence" when it is not.
4. **Sample.** 25 letters from the evidence-v2 run. Refused drafts are not judged.
5. **Privacy.** The quality judge now receives transaction IDs and amounts in its input. The letter it judges already contains them, so this adds no new kind of data, but it is a new flow to the configured model.

**Completeness gate (failing, owner decision needed).** All 50 seed disputes have complete evidence, but only 25 are drafted. The 22 refusals say the letter did not cite the complaint or merchant-evidence types. Three disputes were never attempted. The gate is not changed to pass. Options: make the drafter cite the required types, or change the gate to measure citation coverage.

## Stubs, simulators and what was not built

- **Card networks, banks, payout systems and notifications:** mocked in the simulator (`actions/simulator.py`). No real money moves.
- **Cloud OCR (LlamaParse):** present and opt-in only. Not used for this release. Sends content outside the project if enabled.
- **Vector index:** a stand-in (hashed trigrams), not an embedding model. Declared and accepted by the owner.
- **Customer names in running prose:** partly detected. A spaCy name model (`en_core_web_sm`) masks names in prose: 13 of 20 held-out names (up from 0). 7 two-word names are missed. Precision on 29 non-name texts is 28 of 29, optimistic because the filter was designed on that set. Residual gap accepted by the owner (R-W1-01).
- **Real-time feed:** the live generator is used for events. The live sync was not run for the OCR build.
- **Brief-scale volume:** not built (200 evidence files, 60,000 transactions). The seed is 1,000 to 5,000 transactions.

## Known issues

1. The reason-code classifier does not recognise paraphrased evidence: 0 of 40 held-out texts were classified (39 abstained). Its results on the seed and v2 are circular. See R-R4-01. Closed as cannot-do here: no independent labelled set exists in this repository, so no accuracy claim is made.
2. The fraud rule layer is empty. Device and IP sharing pass every criterion except the duplicate-count exclusion (ADR-007, ADR-014). Kept by owner decision.
3. The v3 test split was not read. The only v3 result is validation: 68.2% recall at the 25% budget (brief target 80%, prototype target 60%).
4. OCR is tested on five clean synthetic PNGs only.
5. The `test_generator_is_deterministic` and `test_generator_reproduces_revision_without_changing_base` tests can fail on Windows with a rename error (`os.replace`, WinError 5). They pass when rerun. On 2026-12-17 the second failed in the full run and on one rerun, then passed on the next. Recorded in the pending list. Cause not confirmed; the generator does not retry on rename.
6. Only device links form cases (ADR-015).
7. The 48-hour window and the priority rule are demo settings, not network rules.

## Test evidence

| Category | Evidence | Result |
|---|---|---|
| Functional and unit | Full unittest suite with the project environment: `D:\capstone\.venv\Scripts\python.exe -m unittest discover -s tests` from `data-pipeline/` | 554 tests run; all pass. Earlier, 12 failed because the live database holds 14 `LIVE-` events. Those tests now run on a seed copy with `LIVE-` rows removed (`tests/seed_copy.py`), and refund tests select only `TXN-` rows. The live database is unchanged. |
| Security and access control | `tests/test_access_control.py`, `tests/test_gateway_profile_tools.py`, `docs/evidence/access_control_negative_tests.md` | Pass |
| Masking and leakage | `tests/test_name_masking.py`, `tests/test_search_masking.py`, `docs/evidence/w1_phase3_name_masking.md` | Pass |
| Scoring and frozen artifacts | `tests/test_scoring_*.py`, `tests/test_scoring_v3.py`, `rules --check`, `model --check`, `split --check` for v2 and v3 | Pass |
| AI quality | Validation metrics (ADR-014); classifier (`docs/evidence/w4_classifier_accuracy.md`); held-out classifier check (`scripts/heldout_classifier_check.py`) | Measured; classifier fails on paraphrase (0 of 40) |
| OCR | `tests/test_tesseract_ocr.py`; `docs/evidence/w2_local_ocr.md` | 4 pass; 5 of 5 PNGs reconcile |
| Multi-agent and agent-to-agent (Requirement 2) | `tests/test_agents.py` (17), `tests/test_agent_messaging.py` (13) | 30 pass |
| Merchant risk monitoring | `tests/test_merchant_risk.py` (15) | 15 pass |
| Model drift monitoring | `tests/test_model_drift.py` (20) | 20 pass |
| Ring verdict (AI and detection quality) | `scripts/evaluate_ring_verdict.py`, 14 seed cases | Case-level precision 1.00, recall 1.00 (small sample; see Requirement 2 limits) |
| Evaluation (DeepEval, deterministic layer) | `tests/test_drafting_eval.py` (12) | 12 pass; 46 of 46 quotes faithful; 0 leaking drafts |
| Evaluation gates | `tests/test_eval_gates.py` (7); `evals/reports/gates.json` | Unit tests pass; gates: 5 of 6 pass (completeness fails) |
| API routes and feedback loop | `tests/test_feedback_and_routes.py` (22); `tests/test_ops_metrics.py` (13) | 35 pass |
| Load, failure and recovery | Not run for this release | Not tested (see exceptions below) |

## Exceptions and limitations

- **Not tested:** the 10,000 TPS load target, the 100 ms P99 scoring latency at scale, failure simulations for the LLM, vector store and event broker, the bad-release drill, and the CI/CD gates. These belong to the brief's Operational and Release sections and are outside Requirement 1 (Basic). The single-process latency measured earlier (P99 about 90 ms on 500 synthetic events) is not a throughput claim.
- **Not built:** brief-scale dataset, multi-region design, key management for the token vault.

## How to run the test suite

From `data-pipeline/`, in the project's virtual environment:

```
python -m unittest discover -s tests
```

The full run takes about 80 to 110 seconds. Run it in the background and read the output file.
