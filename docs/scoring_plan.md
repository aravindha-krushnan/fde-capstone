# Plan: fraud scoring implementation

Written for: the project owner and the reviewers, to show how the scoring work will be done and checked. Tasks are tracked in [todo.md](./todo.md). Decisions are in [ml_decisions.md](./ml_decisions.md) and the [ADRs](./adr/README.md).

Scope: scoring only. Correlation, dispute drafting, the console and approvals come after it.

## Seed and split versions

The original `seed-small` database and its completed model/test report remain on `split_v1` (600/200/200). `seed-small-evidence-v3-5000` is a separate 5,000-row revision with a frozen `split_v2` (3,000/1,000/1,000). The new split is card-grouped and keeps fraud rates close to 30%. Its test set has not been used. The existing scoring commands still load `split_v1`; new model/rule versions must be added before the 5,000-row revision is scored or evaluated.

## Decisions this plan relies on

All selected by the project owner (see `ml_decisions.md`):

- Scores stored in a new `scores` table.
- `scikit-learn` added and pinned in `requirements.txt`.
- Rules become features of a logistic regression model.
- 60% train, 20% validation, 20% test, split by `card_token`, stratified by label.
- Alert budget 25%. Target: at least 60% of fraud caught at that budget.
- The test set is used once, for the final report.

## Phase 0: Setup and checks

1. Confirm the selected database matches its seed and has no live rows. The original baseline has 1,000 transactions; the v3 revision has 5,000.
2. Install scikit-learn, record the installed version, and pin it in `requirements.txt`.
3. Run the existing test suites to confirm the baseline passes before any change.

## Phase 1: Frozen split

1. The split command reads labelled seed transactions and assigns each card to train, validation, or test. Cards stay together, and each set keeps about 30% fraud.
2. The baseline split is frozen locally at `database/ml/split_v1.json` (600/200/200). The 5,000-row revision is frozen locally at `database/ml/split_v2.json` (3,000/1,000/1,000); each has a SHA-256 sidecar. The entire `database/` directory, including frozen ML artifacts, is excluded from Git.
3. Tests verify each split's seed fingerprint, coverage, card separation, counts, and file hash.
4. A split is generated once and never regenerated. Any changed seed or assignment needs a new version and a note in `ml_decisions.md`.

## Phase 2: Features

1. `scoring/features.py` reads silver through a read-only connection and builds one row per transaction.
2. Features: amount, currency, payment method, hour of day, BIN, and counts from earlier transactions (per card in the last hour, per device and per IP over the last day, and so on). Counts use only earlier rows, so no feature looks ahead.
3. A leakage guard refuses to build the matrix if `gt_fraud`, `gt_ring_id`, `txn_id`, `card_token`, `fraud_score`, or `reason_codes` appear in it.

## Phase 3: Rules

1. `scoring/rules.py` holds a small set of rules. Each has a name, a version, a reason code, and a function that returns 0 or 1.
2. Thresholds come from the training split only (for example, the 95th percentile of amount for a customer or segment).
3. Each rule has tests: one case where it fires and one where it doesn't.
4. The rules are frozen as `rules_v1` before the model is fitted.

## Phase 4: Model

1. `scoring/model.py` fits logistic regression on the training split, with rule hits and features as inputs.
2. Validation picks the regularisation strength only. Nothing else is tuned there.
3. The fitted model is saved as JSON (coefficients, scaler means and scales, version). JSON avoids pickle, which can run code when loaded, and keeps the model readable for the demo.
4. Reason codes for a transaction are the rule hits and the largest feature contributions (coefficient × scaled value).
5. If validation shows logistic regression missing the target, stop and report it. Gradient boosting is only tried after the owner approves it.

## Phase 5: Scores table

1. Add `scores` to silver: `txn_id`, `run_id`, `rules_version`, `model_version`, `score`, `alert` (0/1), `reason_codes` (JSON), `scored_at`.
2. Primary key `(txn_id, rules_version, model_version)`, written with `INSERT OR IGNORE`, so re-running is safe.
3. A Pydantic model validates each row before it is written.

## Phase 6: Commands

1. `python -m data_pipeline score`: scores every transaction, including live rows. Live rows have no labels, so they only get scores.
2. `python -m data_pipeline evaluate --split validation`: prints metrics and can be run as often as needed.
3. `python -m data_pipeline evaluate --split test --final`: the one-time test run. It writes a report and records in `metadata` that it ran. A second run is refused unless the owner passes `--rerun`, and that override is logged.

## Phase 7: Evaluation

Reported with counts, on validation and on test:

- Precision and recall at the 25% budget (the headline number).
- Recall at 10%, 20%, and 30% (for the trade-off table).
- How many of the three rings have members in the top 25% (EV-02).
- Whether every flagged transaction has a reason code (FR-06).

If recall at 25% is below 60%, the report says so. The budget and split are not changed after seeing test results.

## Phase 8: Tests

- Rule unit tests (fires and doesn't fire).
- Leakage test (forbidden columns never reach the model).
- Split tests (file hash matches, no card overlap, fraud rate about 30% in each set).
- Idempotency test (scoring twice writes the same rows).
- Independence test (scoring runs with no network and no LLM).
- Evaluation test on a small fixed fixture, checking the precision and recall arithmetic.
- Full suite from `data-pipeline/`, run with the 60-second command timeout.

## Phase 9: Documentation

- `docs/ml_decisions.md`: add the split, rules, and model versions, and the test-run status.
- `docs/architecture.md`: move scoring from "decided" to "built" only after the tests pass.
- `README.md`: add the score and evaluate commands.
- `docs/adr/ADR-003-alert-budget-and-recall-target.md`: add measured results once they exist, including any miss against the target.

## Files

- New: `data-pipeline/data_pipeline/scoring/` (`__init__.py`, `features.py`, `rules.py`, `model.py`, `score.py`, `evaluate.py`, `models.py`), `database/ml/split_v1.json`, `database/ml/model_v1.json`, and tests under `data-pipeline/tests/`.
- Changed: `requirements.txt`, `silver/database.py` (scores table), `cli.py`, `README.md`, and the docs above.

## Risks

- The synthetic rings are easy to spot, so results will look strong. The report must say so.
- The test set has about 60 fraud rows, so results are noisy. Every percentage is shown with its count.
- The first model may miss the 60% target. That is a valid result to report.

## Open points

1. Split and model files stored under `database/ml/`? **Selected:** keep seed and database files local and exclude both directories from Git.
2. Live rows scored and stored, but never used for evaluation (as proposed)?
3. Model saved as JSON rather than a pickle (as proposed)?
