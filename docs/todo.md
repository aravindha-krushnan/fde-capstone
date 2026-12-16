# TODO: Dispute work queue (read-only vertical slice)

> Completed task log. File paths below are as they were when the work was done; see the README's repository layout for current locations (the queue now lives in `data-pipeline/data_pipeline/gold/`, validation models in `silver/models.py` and `gold/models.py`).

Goal: show open disputes from the existing SQLite schema, ordered by source due date, with a configurable demo priority flag for items due within 48 hours. Masked data only. Read-only.

## Findings from inspection

- DB: `data/generated/seed-small/copilot.sqlite3`. Table `disputes` has 50 rows: 40 `open`, 10 `responded`. `due_at` is ISO-8601 UTC with `Z`.
- Metadata `as_of` = `2026-12-14T12:00:00Z`. Use it as the default "now" so output is reproducible.
- Disputes table has no free text and no card data. The sensitive fields live in `transactions` (`card_token`, `bin`, `last4`, `ip`, ...). The queue must not select them.
- Stack: Python 3.13, stdlib only (`sqlite3`, `argparse`, `unittest`). Tests run from `D:\capstone` with `python -m unittest discover -s tests -v`. No new dependencies.
- Pattern to follow: `data/generator_app/` package with `__main__.py` and argparse CLI; `storage.initialize_database` / `insert_*` helpers for test fixtures.

## Plan

1. [x] Create package `copilot_app/` with `__init__.py`.
2. [x] `copilot_app/dispute_queue.py`:
   - Open the DB read-only (`file:...?mode=ro`, `uri=True`).
   - Allowlisted SELECT: `dispute_id`, `txn_id`, `reason_code`, `received_at`, `due_at`, `status`, evidence count (from `evidence_refs`).
   - Filter `status = 'open'`, order by `due_at ASC, dispute_id ASC`.
   - Compute `hours_until_due` relative to `as_of` (argument, else metadata `as_of`, else now).
   - `demo_priority` = `hours_until_due <= window_hours` (default 48, configurable). Overdue items are flagged as overdue. Label it as a demo setting, not a card-network rule.
   - Return plain dicts; no card, IP, device, or customer fields.
3. [x] `copilot_app/__main__.py` and `copilot_app/cli.py`: `python -m copilot_app queue [--db PATH] [--as-of ISO] [--window-hours N] [--json] [--limit N]`.
4. [x] `tests/test_dispute_queue.py` (stdlib unittest, temp DB built with `initialize_database`):
   - Only open disputes returned; ordering by due date, tie-break by id.
   - 48h window boundary: inside, exactly at, outside; configurable window changes flags.
   - Overdue items flagged and not hidden.
   - Read-only: write attempt through the queue connection fails; no rows change.
   - Masking: canary card token / IP / customer id in `transactions` never appears in queue output (dict keys or JSON text).
   - Seed DB smoke test: 40 rows from the starter seed, sorted, and `as_of` default from metadata.
   - CLI smoke test: `--json` output parses and matches the function output.
5. [x] Run `python -m unittest discover -s tests -v` (all tests, including the existing generator tests) and the CLI against the seed DB.
6. [x] Docs:
   - `README.md`: project status (queue implemented, read-only, no analyst console yet), run command, test command.
   - `docs/architecture.md`: one short note under Prototype architecture on the queue and the demo-only 48h flag.
   - `docs/requirements.md` left unchanged: FR-14 is only partly covered (no deadline service, no console).
7. [x] Final report: what is implemented, what is verified, what remains (analyst console, approval queue, evidence search, drafting, scoring).

## Out of scope (explicit)

- No real payment integrations, no network submission, no autonomous actions.
- No invented company policies or card-network deadline rules.
- No writes to SQLite from the queue; no changes to the generator or archived data.
- No commit unless asked.

## Pydantic validation (added)

- [x] `requirements.txt`: `pydantic>=2.7,<3.0` (tested with 2.14.3).
- [x] `data/generator_app/models.py`: `TransactionIn`, `DisputeIn`. Used by `storage.insert_transaction` and `storage.insert_dispute`. Replaces the hand-written `validate_transaction`.
- [x] `copilot_app/models.py`: `QueueRequest`, `QueueSourceRow`, `QueueItem`. Used by `build_queue`.
- [x] `tests/test_validation_models.py`: accept/reject rules, no-echo of PAN values, fail-closed writes, and all 1,000 transactions and 50 disputes in the starter seed.
- [x] Verified: full test run 32/32 OK; rebuilding the starter seed DB produces a SQL dump byte-identical to the pre-change baseline.

## Review

- Tests: `python -m unittest discover -s tests -v` → 13 tests, OK (11 new queue tests, 2 existing generator tests). Installed `requirements.txt` (Pillow) first; the generator test import failed without it.
- CLI: `python -m copilot_app queue --limit 12` against the starter seed → exit 0, 40 open disputes total: 14 overdue (due 2026-12-14T08:00Z), 13 inside the 48h window (due 2026-12-15T12:00Z), 13 later (due 2026-12-19T12:00Z).
- Not committed. New files: `copilot_app/`, `tests/test_dispute_queue.py`, `docs/todo.md`. Modified: `README.md`, `docs/architecture.md`.

---

# TODO: Fraud scoring (in progress)

Full plan and reasoning: [scoring_plan.md](./scoring_plan.md). Decisions: [ml_decisions.md](./ml_decisions.md), [ADRs](./adr/README.md). Status is marked only after the step is verified in code and tests.

## Phase 0: Setup and checks
- [x] Confirm database matches the seed (1,000 transactions, no live rows); stop if not. Verified 2026-12-15: 1,000 transactions, all labelled, no `LIVE-` IDs, seed fingerprint present.
- [x] Install scikit-learn, record the version, pin it in `requirements.txt`. Installed scikit-learn 1.10.0 (numpy 2.5.5); pinned as `scikit-learn==1.10.0`.
- [x] Run the existing test suites to confirm the baseline passes. Verified 2026-12-15: data-pipeline 50 tests OK, copilot-app 3 tests OK, generator 7 tests OK.
- [x] Project virtual environment: `D:\capstone\.venv` (Python 3.13.14), created from `requirements.txt`. All suites re-run under it: 50 / 3 / 7 tests OK. Use this venv for all later steps.

## Phase 1: Frozen split
- [x] Script assigns each card to train/validation/test, stratified by label (about 30% fraud in each set). `data_pipeline/scoring/split.py`; card-grouped greedy search over 200 seeds, keeps the best.
- [x] Write `database/ml/split_v1.json` with each `txn_id`, its set, and a SHA-256 (sidecar `split_v1.sha256`). Written once on 2026-12-15 via `python -m data_pipeline split`; regenerating is refused.
- [x] Test: file hash matches; no card appears in two sets; fraud rate about 30% in each set. Result: train 600 rows / 180 fraud, validation 200 / 60, test 200 / 60 (all 30.0%). 12 split tests; full pipeline suite 62 tests OK.
- [x] Create immutable `seed-small-evidence-v3-5000` from evidence-v2 with 5,000 labelled transactions (1,500 fraud) and 5,000 device events. Source manifest verifies; baseline and evidence-v2 remain unchanged. Seed files are local-only and excluded from Git.
- [x] Freeze `database/ml/split_v2.json`: exactly 3,000 train (900 fraud), 1,000 validation (299 fraud), and 1,000 test (301 fraud). Card separation, coverage, seed fingerprint, and hash verified. Test split not used.
- [ ] Version the rules/model and scoring/evaluation commands for `split_v2`; preserve `rules_v2` / `model_v2` and the existing one-time `split_v1` test report.

## Phase 2: Features
- [x] `scoring/features.py` (`features_v1`): read-only silver read; permitted features only; counts use earlier rows only (sort order: timestamp, txn_id). 15 features.
- [x] Leakage guard: label and output columns are never selected; forbidden names are refused. Tests: labels flipped in records leave features unchanged; adding a later transaction leaves earlier features unchanged; input order does not matter.
- [x] Verified 2026-12-16: 18 feature tests OK; full pipeline suite 80 tests OK. Note: `card_txns_prior_1h` is almost always 0 on the seed (mean 0.003); it is kept, and validation decides whether it helps.

## Phase 3: Rules
- [x] **Re-done 2026-12-16 (ADR-007):** `rules_v2` selected on training rows with the pre-registered criteria. No candidate qualified, so the active rule list is empty. `rules_v1` is archived in `database/ml/archive/`.
- [x] (superseded for `rules_v1`, see above) `scoring/rules.py`: four candidate rules, each with a reason code and a 0/1 output: amount above customer normal, device shared by many cards, IP shared by many cards, card repeat within an hour. Under `rules_v2` none passes the ADR-007 criteria.
- [x] Thresholds computed from the training split only: smallest threshold that fires for at most 5% of training rows. Test: changing validation/test feature values leaves thresholds unchanged.
- [x] Tests: each rule fires and does not fire on fixed cases; reason codes; fire cap; tamper detection. `tests/test_scoring_rules.py`.
- [x] Freeze as `rules_v1` before fitting the model: `database/ml/rules_v1.json` (+ `rules_v1.sha256`), written 2026-12-16 via `python -m data_pipeline rules`; `--check` re-derives the thresholds from the training split. Full pipeline suite: 92 tests OK.
- Note: `card_repeat_within_hour` fires on 0.2% of training rows, so it is a weak rule. It is kept; validation decides whether it helps.

## Phase 4: Model
- [x] (`model_v2`) `scoring/model.py`: logistic regression on training split; C chosen on validation by log loss only (grid 0.01, 0.1, 1, 10). Correction 2026-12-16: this note said C = 0.1, but the saved `database/ml/model_v2.json` has C = 1.0, and the docs use 1.0. The saved file is the source of truth. Inputs: 15 features + 4 rule hits. Test: labels outside training do not change the fit; test labels do not change the choice of C.
- [x] Save as `database/ml/model_v1.json` (coefficients, scaler, version); JSON, no pickle. Written once 2026-12-16 via `python -m data_pipeline model`; `--check` refits and compares. Full pipeline suite: 106 tests OK.
- [x] Reason codes: fired rules whose learned weight pushes the score up, plus the top positive feature contributions.
- [x] Validation check (reporting only): at the 25% budget, 44 of 60 validation fraud caught (recall 73.3%, precision 88%). The 60% target is met on validation; the test set is still untouched.
- [x] Negative rule weights resolved by ADR-007 option A: the binary duplicate rules were removed; raw IP/device counts stay as features. Weights are now all positive for those counts.
- [x] ADR-007 decided 2026-12-16 (option A): `rules_v2` is empty because no candidate passed the training-only criteria. Model refit as `model_v2` on the 15 features. Validation: log loss 0.3119; recall at 25% 73.3% (44 of 60). Test set untouched.

## Phase 5: Scores table
- [x] Add `scores` table to silver: `txn_id`, `run_id`, `rules_version`, `model_version`, `score`, `alert`, `reason_codes` (JSON), `scored_at`. Schema in `silver/database.py` (`SCORES_SCHEMA`, `ensure_scores_table`), with CHECKs on score range and alert values.
- [x] Primary key `(txn_id, rules_version, model_version)`; `INSERT OR IGNORE` in `scoring/score.py`. A replay keeps the first row; a new model or rule version adds rows.
- [x] Pydantic model `scoring/models.py` (`ScoreIn`) validates each row before writing. Every score needs at least one reason code (FR-06). Batches are all-or-nothing.
- [x] Tests: `tests/test_scoring_scores.py` (11 tests): columns and key, replay, invalid rows refused, no value echoed in errors, batch atomicity, unknown transaction refused. Full pipeline suite: 121 tests OK.
- Note: the local `database/copilot.sqlite3` may not have the `scores` table yet. It is created on the first write in Phase 6. All files under `database/`, including ML JSON artifacts, are excluded from Git.

## Phase 6: Commands
- [x] `python -m data_pipeline score`: scores all transactions, including live rows. Verifies the frozen split, rules and model first; alert = top 25% of the run; every score has at least one reason code. Run 2026-12-16: 1,000 rows written to `scores` (250 alerts). A replay writes 0 new rows.
- [x] Reason codes name the side of each feature's mean (above or below), not a claim the transaction lacks. Earlier version assigned `NIGHT_TRANSACTION` to daytime rows; caught by inspection and fixed. Scores were cleared and rewritten.
- [x] `python -m data_pipeline evaluate --split validation`: repeatable, writes nothing. Headline at 25%: 44 of 60 fraud caught (73.3%), precision 88.0%. Rings in the top 25%: RING-001 14/18, RING-002 17/21, RING-003 13/21.
- [x] `python -m data_pipeline evaluate --split test --final`: implemented and tested on a copy. Refuses without `--final`; first run recorded in metadata key `test_evaluation`; second run refused unless `--rerun`, which is logged in `test_evaluation_reruns`. **Not run on the real database.** The one-time test run is Phase 7.
- Tests: `tests/test_scoring_commands.py` (11). Full pipeline suite: 132 tests OK.
- Open point: the model's learned signs produce some reasons that may look odd in a demo (for example, LOW_AMOUNT, CUSTOMER_HISTORY_LOW, DAYTIME_TRANSACTION raise the score). They follow from the training data and are reported as learned, not as business rules.

## Phase 7: Evaluation
One-time test run done 2026-12-16: `python -m data_pipeline evaluate --split test --final` (recorded as `test_evaluation`, first run). Do not rerun; a rerun needs `--rerun` and is logged. Test results were not used to change anything.
- [x] Precision and recall at 25% budget, with counts (headline). Test: 40 of 60 fraud caught, recall 66.7%, precision 80.0% (50 alerts). Validation for reference: 44 of 60, recall 73.3%, precision 88.0%.
- [x] Recall at 10%, 20%, 30%. Test: 28.3% (17/60), 56.7% (34/60), 75.0% (45/60). Validation: 33.3%, 63.3%, 81.7%.
- [x] Ring coverage (EV-02), test split: RING-001 16 of 24 members in the top 25%; RING-002 10 of 16; RING-003 14 of 20. Validation: RING-001 14/18, RING-002 17/21, RING-003 13/21.
- [x] Every flagged transaction has a reason code (FR-06): 50 of 50 on test, 50 of 50 on validation.
- [x] Recall at 25% is 66.7%, above the 60% target, so it is not reported as a miss. Budget and split unchanged.

## Phase 8: Tests
- [x] Rule tests (fires and does not fire): `tests/test_scoring_rules.py`.
- [x] Leakage test: `tests/test_scoring_features.py`, `tests/test_scoring_model.py`.
- [x] Split tests: `tests/test_scoring_split.py`.
- [x] Idempotency test (scoring twice writes the same rows): `tests/test_scoring_commands.py::test_replaying_the_same_scoring_writes_nothing_new`, `tests/test_scoring_scores.py`.
- [x] Independence test (scoring runs with no network and no LLM): `tests/test_scoring_checks.py`. Static scan of the scoring package imports, plus a run with sockets patched to fail.
- [x] Evaluation arithmetic test on a small fixed fixture: `tests/test_scoring_checks.py` (10 rows, hand-worked counts). `evaluate.py` now uses the pure `budget_metrics` function.
- [x] Full suite from `data-pipeline/` with the 60-second timeout: 139 tests OK, about 22 s.
- Fix made during this step: two evaluate tests copied the real DB, which now holds the test-run record, so they failed. They now clear the record in their copy only.

## Phase 9: Documentation
- [x] `docs/ml_decisions.md`: split, rules and model versions, and test-run status (step 5 done; C = 1.0).
- [x] `docs/architecture.md`: scoring moved from "decided" to "built and evaluated" (tests pass).
- [x] `README.md`: scoring section with score and evaluate commands; project status updated.
- [x] `docs/adr/ADR-003-alert-budget-and-recall-target.md`: results added. Target met on test (66.7% recall, 80.0% precision at 25%), so no miss.

## Open points (confirmed)
- [x] Split and model files under `database/ml/` (commit `cb7abee` historically); these artifacts are now local-only and excluded from Git with the `database/` directory.
- [x] Live rows scored and stored, never evaluated. Scoring covers all rows; evaluation only selects transactions assigned to a split, and live rows have no split.
- [x] Model saved as JSON, not pickle (`database/ml/model_v2.json`).

---

# TODO: Alert correlation into cases and rings (planned)

Full plan and reasoning: [correlation_plan.md](./correlation_plan.md). Status is marked only after the step is verified in code and tests. Baseline numbers (2026-12-16): 250 alerts; card-only links leave 31 multi-alert groups, of which 8 are pure.

## Phase 0: Setup and checks
- [x] Confirm the database has 1,000 transactions, 5,000 entity links, and 250 alerts for `rules_v2` / `model_v2`. Verified 2026-12-16. Also found the frozen split, rules and model files failed their hash checks because of CRLF line endings on checkout; fixed with `.gitattributes` (`database/ml/** -text`) and restored from git. All three `--check` commands pass.
- [ ] `correlation/checks.py`: repeatable fan-out and card-only baseline. Not built; the baseline numbers are in ADR-008 (from one-off queries).
- [x] Confirm the open scope decisions: test split left alone; report on training and validation only; alert set and storage as planned (confirmed 2026-12-16).

## Phase 1: Link policy
- [x] ADR-008 (link policy): candidate list, pre-stated criteria, Phase 0 numbers. `docs/adr/ADR-008-link-policy-for-correlation.md`.
- [x] Evaluate candidate policies on training only (ring recall, purity, case sizes). 186 candidates, 14 eligible; validation reported after the choice as a check.
- [x] Freeze `database/ml/links_v1.json` and `links_v1.sha256`; `python -m data_pipeline links --check` re-derives the choice. Selected: types = device, fan-out cap 43.

## Phase 2: Entity graph (read-only)
- [x] Read `entity_links` / `entities` read-only (`correlation/policy.py`, `load_links`); apply the policy in `correlation/graph.py`, which returns cases with their shared entity IDs. Edges are implicit in the union-find, not returned as a separate list.
- [x] Refuse the policy if its file does not verify (`verify_policy`, used by `correlate` and `evaluate-cases`).
- [x] Tests (`tests/test_correlation.py`): fan-out cap drops high-fan-out entities; disallowed types add no edges; input order does not matter.

## Phase 3: Case builder
- [x] `correlation/graph.py`: connected components over linked alerts (union-find, deterministic order); deterministic case IDs (`case_id_for`).
- [x] `correlation/models.py` (`CaseIn`): validates before writing; at least two members and one shared entity (FR-06); token-shaped entities only. `CaseMemberIn` is not a separate model; members are validated inside `CaseIn`.
- [x] Tests: components correct on a fixed fixture; input order does not change the result; singletons are not cases.

## Phase 4: Storage
- [x] `cases` and `case_members` tables in silver (`correlation/store.py`): keys, CHECKs, status column.
- [x] `INSERT OR IGNORE`; all-or-nothing batches; replays write nothing new. Verified: second `correlate` run wrote 0 cases.
- [x] Tests: replay; invalid case writes nothing; members unique per case; non-token values refused (`tests/test_correlation.py`).

## Phase 5: Commands
- [x] `python -m data_pipeline correlate`: verifies frozen inputs; builds cases from all alerts and writes them. Run: 250 alerts, 14 cases, 231 members. Note: this covers test-split alerts too, but no label or metric from the test split is used.
- [x] `python -m data_pipeline evaluate-cases --split train|validation`: ring metrics, writes nothing.
- [x] Removed: no test-split evaluation command. `evaluate-cases --split test` is refused (decision 2026-12-16: test split left alone).
- [x] Tests on a copy of the database for store and correlate; the frozen policy verifies on the real database.

## Phase 6: Ring evaluation (EV-02, FR-08)
- [x] Per ring: alerted members and members in pure ring cases, for training and validation.
- [x] Overall: cases, pure ring cases, mixed cases, non-ring cases, largest case, for training and validation.
- [x] Each of RING-001/002/003 recovered in a pure case on training (all three) and on validation (all three). No miss to report.

## Phase 7: Tests
- [x] Leakage: clearing `gt_ring_id` / `gt_fraud` leaves cases unchanged (`test_cases_do_not_depend_on_ring_or_fraud_labels`).
- [x] Idempotency: correlating twice writes the same rows (store replay test; live `correlate` run twice).
- [x] Independence: selection and correlation run with sockets patched to fail. Scoring-style import scan not added for `correlation/`; the socket test is the check.
- [x] Masking: raw account numbers and IP addresses are refused and not echoed (`CaseModelTests`). Cases hold only entity tokens.
- [x] Full suite from `data-pipeline/`: 165 tests OK, about 25 s (timeout 60 s).

## Phase 8: Documentation
- [x] `docs/architecture.md`: correlation moved to "built, evaluated on training and validation only" after tests passed.
- [x] `README.md`: links, correlate and evaluate-cases commands; project status.
- [x] `docs/ml_decisions.md`: D7 link policy and the test-read status.
- [x] ADR-008: criteria, training and validation results. No ring missed on either split.

---

---

# TODO: Retrieval layer with FTS5 (built, 2026-12-16)

Full plan and reasoning: [retrieval_plan.md](./retrieval_plan.md). Decisions and results: [ADR-009](./adr/ADR-009-keyword-retrieval-with-fts5.md). Keyword retrieval only; no LLM, no vector store. Status is marked only after the step is verified in code and tests.

Defaults used (the four decisions in the plan were not answered explicitly, so the recommended option was taken): index in the silver database; first scope = merchant evidence, risk policies and complaints; authorization is a caller-supplied principal (stub); vector search deferred.

## Phase 0: Setup and checks
- [x] FTS5 available in the project Python (SQLite 3.50.4). Checked 2026-12-16.
- [x] Counts confirmed: 52 merchant evidence, 5 risk policies (10 chunks), 50 complaints, 50 disputes.
- [x] Decisions taken as defaults (see note above); owner review still open.
- [x] Environment for the vector track checked, not used: ChromaDB 1.5.9, openai 3.71.0, LlamaParse PNG parse (see the environment notes in the conversation log; not part of this plan's build).

## Phase 1: Masking gate (prerequisite)
- [x] `silver/masking.py` extended: phone numbers, UPI handles, IFSC codes, account numbers after an account label, IPv4 addresses. Card numbers and emails unchanged.
- [x] Unit tests for each pattern and negative tests (amounts, dates, versions, transaction IDs unchanged): `tests/test_search_masking.py` (8 tests).
- [x] Canary test: seeded values are masked and `leak_findings` returns nothing afterwards.
- [x] Impact on stored seed text measured: 0 of 107 texts change; 0 leak findings.
- Limit: bare account numbers (no label) and names/addresses are not masked.

## Phase 2: Schema and index build
- [x] `search_docs` (metadata) and `search_fts` (FTS5, `unicode61`) tables; `search_index_version` in metadata. `search/index.py`.
- [x] Pure chunker (paragraph, 800 characters, exact offsets) and `SearchDocIn` validation with the leak gate: `search/chunker.py`, `search/models.py`.
- [x] Idempotent full rebuild in one transaction (deviation: full rebuild instead of per-source; the corpus is small).
- [x] Tests: offsets kept; rebuild gives the same rows; a gate failure leaves the previous index untouched; a sensitive canary in source never reaches the index; invalid chunks refused without echo.
- Result: 112 chunks from 107 sources; index `idx_8d1d48855bc2`, unchanged on rebuild.

## Phase 3: Query and filters
- [x] Sanitiser (alphanumeric tokens, quoted, at most 20) and BM25 search with `snippet()` excerpts, filters (merchant, reason code, payment method, source type, dates), and `no_evidence` result: `search/query.py`.
- [x] Tests: FTS operators in input are plain words; empty input gives `no_terms`; unknown term gives `no_evidence`; each filter narrows; invalid k and dates refused.

## Phase 4: Authorization
- [x] Principal (role, merchant scope, entitlements), enforced in the same SQL statement as the filters: `search/authz.py`.
- [x] Negative tests, denials logged with role and reason only: merchant user asking for another merchant (IDOR) refused; unknown role refused; merchant user without scope refused; restricted fixture hidden from analyst and unentitled investigator; visible only with the entitlement; revoked entitlement takes effect on the next search; restricted note not reachable through a merchant filter.
- Limit: the restricted case uses a fixture row in a temporary copy, because the seed has no investigation notes. Authentication is not built.

## Phase 5: Commands
- [x] `python -m data_pipeline index` (rebuilds from silver; the gate runs inside the build).
- [x] `python -m data_pipeline search "<query>" [filters] [--role] [--merchant-scope] [--entitlement]`.
- [x] Added beyond the plan: `dispute-evidence DISP-ID` and `eval-retrieval` (Phases 6 and 7 as commands).
- [x] Tests on copies of the database: index, search, refused merchant, dispute evidence, evaluation.

## Phase 6: Dispute evidence retrieval (FR-11, FR-13)
- [x] Evidence set for a dispute: merchant evidence by `dispute_id`, complaints by the disputed transaction, each with a citation: `search/evidence.py`.
- [~] Required evidence per reason code: a PROPOSED table in code, not yet reviewed by the project owner. Until it is approved, the status is a proposal, not a decision.
- [x] Missing evidence types reported as `insufficient`, with the missing list.
- Baseline result: 1 of 50 disputes complete; 49 insufficient, almost all because no complaint is linked to the disputed transaction.
- [x] Added opt-in `seed-small-evidence-v2`; the baseline seed remains unchanged. V2 replaces generic evidence with reason-specific synthetic records and adds one complaint per dispute.
- [x] Indexed dispute-linked complaints with reason metadata so reason-filtered search can return them.
- V2 result against the proposed table: 50 of 50 linked complete; see [seed_evidence_v2.md](./seed_evidence_v2.md). This is a lexical fixture, not a production-quality result.

## Phase 7: Evaluation (EV-03, EV-08)
- [x] Golden set from the seed: query from a fixed phrase per reason code plus merchant and reason filters; expected = merchant evidence chunks with that `dispute_id`; the query never contains identifiers or labels (tested).
- [x] Recall at 5, search completeness, linked completeness, latency p50 and p95, with counts and the list of misses. `search/evaluate.py`.
- [x] Control added: the same phrase with no filters (0.0% recall). The filters do most of the work.
- Result (k = 5): recall 50.0% with filters (25 of 50 with full recall); control 0.0%; search completeness 8.0%; latency p50 0.69 ms, p95 0.87 ms.
- Per reason: goods_not_received 100% (8 disputes); fraudulent_transaction 100% (17), both driven by the filters; service_not_provided 0% (12) and duplicate_processing 0% (13), because the evidence text shares no words with the phrase.
- Target from the brief (dispute evidence completeness of at least 90%): **not met** (8% search completeness; 1 of 50 linked complete). Reported as a miss.
- V2 result (k = 5): 100% filtered recall and search completeness; unfiltered recall remains 0%. V2 includes the golden phrases by design, so this is a pipeline positive control only.

## Phase 8: Tests
- [x] Masking gate and canary (Phase 1): `tests/test_search_masking.py`.
- [x] FTS injection and filter tests, chunker, validation, index, authorization: `tests/test_search.py` (31 tests).
- [x] Dispute evidence, evaluation (including the control and identifier-free queries), CLI: `tests/test_search_evidence.py` (15 tests).
- [x] Evidence-v2 generation, manifests, references, masking, filtered evaluation, alternate build CLI, and fake-model drafting: `tests/test_seed_evidence_v2.py` (11 tests).
- [x] Full pipeline suite after the revision: 304 tests OK.
- [x] Full pipeline suite from `data-pipeline/`: 216 tests OK, about 26 s (60-second timeout).
- [x] V2 leak canary is masked before silver storage and FTS indexing (`tests/test_seed_evidence_v2.py`). Drafting prompt/response leakage is covered by `tests/test_drafting.py`; vector embeddings remain unbuilt.

## Phase 9: Documentation
- [x] `docs/architecture.md`: retrieval moved to "built, evaluated on the seed"; vector path and drafting stated as not built.
- [x] `README.md`: search, dispute-evidence and eval-retrieval commands; no-LLM statement.
- [x] ADR-009: FTS5 keyword retrieval, options, decision, results with the control, trade-offs.
- [x] `docs/seed_evidence_v2.md`: revision contents, reproducible commands, results and limits.

## Open items for the project owner
- [ ] Review `REQUIRED_EVIDENCE` (`search/evidence.py`) before any real use.
- [x] Preserve the sparse original seed as baseline and add complete, reason-specific evidence as an opt-in revision.
- [x] Add service and duplicate reason evidence in V2; the baseline's generic evidence remains unchanged.
- [ ] Confirm the four planning defaults (index location, first scope, authorization stub, vector deferred).

---

# TODO: Privileged-action approval workflow (built, 2026-12-16)

Full plan: [approval_plan.md](./approval_plan.md). Decision: [ADR-010](./adr/ADR-010-privileged-action-workflow.md). Walk-through evidence: [approval_walkthrough.md](./evidence/approval_walkthrough.md). Status is marked only after the step is verified in code and tests.

## Phase 0: Setup and checks
- [x] Latest commit checked (`8c47dd4`, FTS5 retrieval, on `main`). Working tree was clean before this step.

## Phase 1: Storage and policy
- [x] `privileged_actions`, `action_approvals`, `action_events` (append-only: triggers refuse UPDATE and DELETE). `actions/workflow.py`.
- [x] Action types `payout_hold` and `refund`; approver roles and approval counts by type and amount. `actions/policy.py`.
- [x] Simulator state tables and read-back helpers. `actions/simulator.py`. Declared as simulated in ADR-010.

## Phase 2: Proposal
- [x] Pydantic `ProposalIn` with shape checks and the leak gate on reason, impact and rollback text. `actions/models.py`.
- [x] Target, currency, refundable amount, merchant hold, case link and requester role checked before any write.
- [x] Idempotency key: same proposal returns the existing action; a different proposal under the same key is refused.

## Phase 3: Approval, rejection, execution, reversal
- [x] Two approvers for high-impact actions; one approver otherwise; senior approver for high-value refunds.
- [x] No self-approval or self-reversal; one decision per approver.
- [x] Execute only from `approved`, in the same transaction as the simulator write; a second execute is refused.
- [x] Read-back verification after execute and after reverse.

## Phase 4: Audit and refusals
- [x] Every refusal, including unauthorised attempts and leak blocks, is written and committed; the refusal changes no state.
- [x] Audit detail holds identifiers and reason codes only.

## Phase 5: Commands and tests
- [x] `python -m data_pipeline action propose|approve|reject|execute|reverse|show|list`. Exit codes: 0 ok, 1 refused, 2 invalid input, 3 denied.
- [x] `tests/test_actions.py`: 29 tests on temporary copies. Full pipeline suite: 245 tests OK.
- [x] Walk-through on a copy of the database: `docs/evidence/approval_walkthrough.md`.

## Known gaps (recorded in ADR-010)
- [ ] Actor identity is declared on the command line, not authenticated. Production needs an identity provider.
- [ ] Verification-failure path is written but not exercised by a test.
- [ ] Case status is not changed by an action; the case gets the action in its history only (`cases` allows status `open` only).
- [ ] Card block, account block and representment submission are not built; the same workflow can take them.
- [ ] The dispute drafting step should call `propose` for a representment, which is not wired yet.

---

# TODO: Dispute drafting with LLM judge and deterministic checks (built, 2026-12-16)

Plan: [drafting_plan.md](./drafting_plan.md). Decision: [ADR-011](./adr/ADR-011-llm-drafting-with-deterministic-checks.md). Live run: [drafting_live_run.md](./evidence/drafting_live_run.md).

## Phase 1: Drafting contract and checks
- [x] Evidence-gated service: `insufficient` with no model call; authorised excerpts only; `llm_disabled` / `llm_unavailable` degrade. `drafting/service.py`.
- [x] Strict answer schema (extra keys refused); verbatim quote check against the cited excerpt; coverage of required evidence types; leak gate on prompt, answer and letter. `drafting/models.py`, `validate.py`.
- [x] Letter composed by code from quotes only. `drafting/letter.py`.
- [x] Prompt-injection tripwire: instruction-like text in authorised evidence stops the draft before any call. Heuristic, tested as such.
- [x] Every attempt stored in `dispute_drafts`. `drafting/store.py`.

## Phase 2: Model adapter
- [x] OpenAI adapter, model from `LLM_MODEL`, timeout and one retry, errors reduced to the type name. `drafting/llm.py`.
- [x] Found and fixed: JSON output needs the word "json" in the input (BadRequestError on the first live attempt).

## Phase 3: Representment as a privileged action
- [x] `representment` action type: two senior approvers, amount and currency from the transaction, draft must be a complete letter for the same dispute, one active representment per dispute.
- [x] Simulated submission; dispute status `responded` on execute, back to `open` on reverse; second submission refused while not open.

## Phase 4: Tests and runs
- [x] `tests/test_drafting.py`: 24 tests, fake model only. Full pipeline suite: 269 tests OK.
- [x] Live run on copies of the seed: DISP-0000024 withheld twice (`insufficient_relevance`), stable across runs.
- V2 fake-model check: cited drafts produced for one dispute of each of the four reason types. No live LLM call was made; the two-letter live target remains unverified.
- [ ] Brief target of at least two cited letters: **not met** on the seed (one complete dispute, judged not relevant).

## Known gaps
- [ ] LLM-as-judge for letter quality (brief Requirement 2): not built.
- [ ] Relevance is a model judgment. The checks prove quotes and coverage, not argument quality.
- [ ] The original baseline remains sparsely linked; V2 addresses coverage in a separate revision. Review `REQUIRED_EVIDENCE` before treating V2 completeness as a business rule.
- [ ] Injection tripwire is a heuristic. Test set covers the obvious forms only.
- [ ] Authentication of actors (unchanged from approval workflow).

---

# TODO: Access control negative tests through the gateway (built, 2026-12-16)

Plan: [access_control_plan.md](./access_control_plan.md). Evidence: [access_control_negative_tests.md](./evidence/access_control_negative_tests.md).

- [x] Principals, sessions and append-only `access_audit` (`gateway/store.py`). Role and entitlements read on every call; no cache.
- [x] Gateway with eight tools; unknown tools refused; every allowed call and denial audited (`gateway/gateway.py`).
- [x] Card data: `reveal_card_data` refused for every role; lookups return tokens and last four only.
- [x] IDOR: transaction, dispute and evidence reads refused across merchants.
- [x] Restricted notes hidden from search, evidence and drafting unless entitled; revocation applies on the next call.
- [x] Injection: complaint text stops drafting before any model call; extra proposal fields refused.
- [x] Revocation: principal and entitlement revocation on the next call.
- [x] Unmask refused for every role (no vault).
- [x] `tests/test_access_control.py`: 24 tests. Full pipeline suite: 293 tests OK.

## Known gaps
- [ ] Authentication: sessions are issued by test code, not an identity provider.
- [ ] Unmasking with entitlement and the tokenisation vault: not built.
- [ ] Free-text intent routing: not built (tools are structured).
- [ ] Copilot API transport (HTTP, idempotency keys on requests): not built; the gateway is the function the API would wrap.
