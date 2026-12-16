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
- Note: the committed `database/copilot.sqlite3` does not have the `scores` table yet. It is created on the first write in Phase 6.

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
- [x] Split and model files under `database/ml/`, committed (commit `cb7abee`).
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
