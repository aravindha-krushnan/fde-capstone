# ADR-014: Rules v3 and model v3 on split_v2 (pre-registration)

**Status:** Pre-registered 2026-12-16. Written before any `rules_v3` or `model_v3` file exists and before any selection or fit runs on `split_v2`. The criteria are the ADR-007 criteria, unchanged.

## Context

- `rules_v2` (no active rules) and `model_v2` were fitted on `split_v1`, the 1,000-row seed (600 / 200 / 200). Their test split was read once, before ADR-007 (see ADR-007 and ADR-005).
- `split_v2` is the frozen card-grouped split of the 5,000-row seed `seed-small-evidence-v3-5000`: 3,000 train, 1,000 validation, 1,000 test (fraud 900 / 299 / 301). Its test split has never been read.
- `split_v2` binds to the seed fingerprint of `seed-small-evidence-v3-5000`. The database built from that seed is `database/copilot-5000-v3.sqlite3`. `split --version split_v2 --check` passes against it (checked 2026-12-16). The database `copilot-names-v4.sqlite3` is built from a later seed revision, so `split_v2` does not verify against it, and it is not used here (see `docs/seed_names_v4.md`).
- ADR-007 (Accepted) lists the criteria and the empty-outcome options. The owner chose option A: an empty rule set is an acceptable outcome.

## Candidate pool

The four candidates in `RULE_SPECS` (`data_pipeline/scoring/rules.py`), unchanged:

1. `amount_above_customer_normal`, feature `amount_vs_customer_median_log`.
2. `device_shared_by_many_cards`, feature `device_cards_prior_24h`.
3. `ip_shared_by_many_cards`, feature `ip_cards_prior_24h`.
4. `card_repeat_within_hour`, feature `card_txns_prior_1h`.

No candidate is added, removed or re-specified after this ADR.

## Selection criteria (unchanged from ADR-007)

Applied to **training rows of `split_v2` only**:

1. Fire rate at most 5% (`TRAIN_FIRE_CAP`). The threshold is the smallest value that meets the cap.
2. Fires on at least 20 training rows (`MIN_FIRED_TRAIN`).
3. Fraud rate among fired training rows is at least 2 times the training base rate (`MIN_LIFT`). With the base rate near 30%, that is about 60%.
4. The feature is not a raw count already in the model (`DUPLICATE_RAW_FEATURES`: `device_cards_prior_24h`, `ip_cards_prior_24h`). Those two candidates are excluded by this criterion whatever their statistics.

## Outcome rule

- Every candidate that passes all four criteria becomes an active rule in `rules_v3`.
- If no candidate passes, `rules_v3` has no active rules. That is a reported result, not a failure, and the criteria are not relaxed to produce a rule.
- The selection report lists every candidate with its statistics and its reasons for being kept or dropped.

## Model v3

- Inputs: the 15 features of `features_v1`, plus one 0/1 column per active rule (ADR-004). With no active rules, the model has the 15 features.
- Method and grid as `model_v2`: logistic regression (lbfgs), standardised with training means and scales, `C` chosen from `(0.01, 0.1, 1.0, 10.0)` on **validation log loss only**. Ties go to the smaller `C`.
- Fit on training rows of `split_v2` only.
- Frozen as `database/ml/model_v3.json` with a SHA-256 sidecar. `verify_model` refits and compares.

## Evaluation rules

- Validation metrics (log loss, and recall and precision at the 25% alert budget from ADR-003) are reported after the choice. They are not used to choose rules, thresholds or `C` beyond the log-loss rule above.
- **The test split is not read.** The code path for model and rule evaluation refuses `which="test"`. Reading the test split requires a separate owner decision, recorded in `docs/ml_decisions.md`.
- `model_v2` is not compared with `model_v3` on the same rows. `model_v2` was fitted on `split_v1`, which is a different database and a different population. Any comparison would mix data effects with model effects. Only `model_v3` is reported on `split_v2`, against a baseline with no rules (the same procedure, 15 features).

## What is not allowed

- Changing a criterion, threshold rule, candidate or `C` grid after the results are seen.
- Editing frozen artifacts: `rules_v2`, `model_v2`, `links_v1`, `split_v1`, `split_v2`, the recorded `test_evaluation`.
- Reading the `split_v2` test split.

## Consequences

- If rules pass, streaming scoring must apply them (`apply_rules`) instead of refusing, and batch and streaming must agree on rule hits. If no rule passes, streaming keeps the refusal for active rules, which then never fires.
- ADR-007 is updated to say which of its outcomes applies to `split_v2`. ADR-004 gets a note for the outcome.
- Results describe the synthetic seed. They are not evidence about real fraud.

## Owner decisions (2026-12-16)

- **Duplicate-count exclusion kept.** The device and IP candidates stay excluded under criterion 4. The finding (both pass criteria 1 to 3 on split_v2) is recorded as a known limitation of the release, not as a reason to change the criteria. Revisiting it would need a new pre-registered ADR and a new version.
- **v3 test split not read.** Recorded as a limitation: there is no test-set result for rules_v3 or model_v3 in this release. The validation result (68.2% recall at the 25% budget) is the reported result.

## Results (2026-12-16)

Run on `database/copilot-5000-v3.sqlite3` (built from `seed-small-evidence-v3-5000`; `split --version split_v2 --check` passes). Frozen files: `database/ml/rules_v3.json`, `model_v3.json`, each with a SHA-256 sidecar. `rules --check` and `model --check` pass.

**Rule selection (training rows only, 3,000 rows, 900 fraud, base rate 30%):**

| Candidate | Threshold | Fired (train) | Fraud when fired | Precision | Lift | Result |
|---|---:|---:|---:|---:|---:|---|
| Amount above customer normal | 1.245 | 150 | 41 | 27.3% | 0.91 | Dropped: lift below 2.0 |
| Device shared by many cards | 5.0 | 54 | 42 | 77.8% | 2.59 | Dropped: duplicates a raw count (criterion 4) |
| IP shared by many cards | 10.0 | 118 | 96 | 81.4% | 2.71 | Dropped: duplicates a raw count (criterion 4) |
| Card repeat within an hour | 1.0 | 4 | 1 | 25.0% | 0.83 | Dropped: fired on fewer than 20 rows; lift below 2.0 |

**Outcome: `rules_v3` has no active rules**, as the outcome rule allows. The model uses the 15 features.

*Finding, not acted on.* The device and IP candidates pass criteria 1 to 3 on this split, with lift 2.6 and 2.7. They are excluded only by criterion 4, the duplicate-raw-count exclusion that ADR-007 set before any data was seen. Removing that exclusion would change the criteria after seeing results, so it is not done here. Any change to it needs a new pre-registered ADR and a new version.

**Model: `model_v3`.** Logistic regression on the 15 features. C = 1.0, chosen on validation log loss (grid: 0.01 → 0.33656, 0.1 → 0.33041, 1.0 → 0.33029, 10.0 → 0.33029). Fitted on 3,000 training rows (900 fraud).

**Validation (reporting only, 1,000 rows, 299 fraud):**

| Alert budget | Alerts | Fraud caught | Precision | Recall |
|---:|---:|---:|---:|---:|
| 10% | 100 | 95 | 95.0% | 31.8% |
| 20% | 200 | 169 | 84.5% | 56.5% |
| 25% (headline) | 250 | 204 | 81.6% | 68.2% |
| 30% | 300 | 233 | 77.7% | 77.9% |

At the 25% budget, recall is 68.2%. ADR-003 sets the prototype target at 60% recall, so this meets that target **on validation**. The brief's production target of 80% is not met. The 25% budget means reviewing a quarter of all transactions.

**Test split: not read.** `evaluate --split test --scoring v3` is refused, and the refusal writes nothing (tested). The test result for v3 needs a separate owner decision.

**Batch scoring:** 5,000 rows scored with `model_v3` and `rules_v3`; every row carries at least one reason code; 1,250 alerts at the 25% budget.

**Not compared with v2.** `model_v2` was fitted on `split_v1`, a different database, so no like-for-like comparison is reported.

**Streaming.** Streaming now applies active rules (see `scoring/stream.py`). It is tested against batch with a synthetic active rule on the v2 seed copy (`tests/test_scoring_v3.py`), because `rules_v3` has none.
