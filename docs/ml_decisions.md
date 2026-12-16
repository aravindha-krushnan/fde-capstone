# ML decisions (status)

Written for: the project owner, as a quick status page for the ML part. The full reasoning and trade-offs are in the [ADRs](./adr/README.md). The plain-language background is in [ml_understanding.md](./ml_understanding.md).

Last updated: 2026-12-16. All decisions below are selected by the project owner.

| ID | Decision | Selected value | Status |
|---|---|---|---|
| D1 | Where scores are stored | New `scores` table, one row per transaction per scoring run | Selected |
| D2 | Dependency for the model | Add `scikit-learn` to `requirements.txt` (pin the version) | Selected |
| D3 | Live-demo recall target | At least 60% of fraud caught | Selected |
| D3 | Alert budget | 25% of transactions flagged for review | Selected |
| D4 | How rules are combined with the model | Rules are optional features of the model (ADR-004); one ranking. Currently no rules are active (`rules_v2` empty, ADR-007 option A) | Selected |
| D7 | Alert correlation (cases) | Link policy `links_v1` (ADR-008): device links, fan-out cap 43. Chosen on training only; validation reported as a check; test split not read | Selected 2026-12-16 |
| D5 | Data split | 60% train, 20% validation, 20% test; split by `card_token`, stratified by label. `split_v1` is the 1,000-row baseline; `split_v2` is the 5,000-row seed revision. | Selected |
| D6 | Model type | Logistic regression; gradient boosting only if logistic regression misses the target on validation | Selected |

## Rules that follow from these decisions

- The test set is used once, for the final report. No rule, threshold, or model choice is made from test results.
- Recall is reported on the test set with counts, not on the live feed (the live feed is unlabelled).
- The 25% budget must be checked against measured test-set precision. At 25% the 60% recall target needs about 72% precision. If the measured precision is lower, the result is reported as a miss; the budget or target is not changed after seeing the test set.
- Label columns (`gt_fraud`, `gt_ring_id`) and `txn_id` are never model features.

## Still to build (in order)

1. Frozen split file, saved before any rule is written. **Done 2026-12-15:** `database/ml/split_v1.json` (hash in `split_v1.sha256`). Train 600 rows (180 fraud), validation 200 (60), test 200 (60); no card in two sets.
2. Rules, designed from the training split only. **Re-done 2026-12-16 (ADR-007):** `rules_v2` has no active rules, because no candidate passed the criteria on training rows. `rules_v1` is archived.
3. Logistic regression on the permitted features. **Done 2026-12-16:** `model_v2` (15 raw features, no rules), C = 1.0 in `database/ml/model_v2.json`; validation recall at 25% is 73.3% (44 of 60). `model_v1` is archived.
4. Scores written to the `scores` table with rule and model versions. **Done 2026-12-16 (schema and writer):** table, validation and idempotent writes are tested. Populated 2026-12-16 by `python -m data_pipeline score` (1,000 rows, model_v2 / rules_v2).
5. Test-set report: precision and recall at 25%, with counts. **Done 2026-12-16:** one-time run recorded in the metadata as `test_evaluation`. At 25%: 40 of 60 fraud caught, recall 66.7%, precision 80.0%. The 60% target is met. Results are in [ADR-003](./adr/ADR-003-alert-budget-and-recall-target.md#results-measured-2026-12-16).

6. Larger seed. **Done 2026-12-16:** `seed-small-evidence-v3-5000` contains 5,000 labelled transactions (1,500 fraud). `database/ml/split_v2.json` assigns exactly 3,000 train, 1,000 validation, and 1,000 test rows, with no card crossing splits. Fraud counts are 900, 299, and 301. Its test split has not been used. The existing `rules_v2`, `model_v2`, `links_v1`, and test report remain based on `split_v1`; fitting and evaluating new artifact versions on `split_v2` is the next scoring task.

The step-by-step plan is in [scoring plan](./scoring_plan.md). The model and rule artifacts have not yet been re-versioned for `split_v2`.
