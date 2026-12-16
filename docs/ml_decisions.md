# ML decisions (status)

Written for: the project owner, as a quick status page for the ML part. The full reasoning and trade-offs are in the [ADRs](./adr/README.md). The plain-language background is in [ml_understanding.md](./ml_understanding.md).

Last updated: 2026-12-15. All decisions below are selected by the project owner.

| ID | Decision | Selected value | Status |
|---|---|---|---|
| D1 | Where scores are stored | New `scores` table, one row per transaction per scoring run | Selected |
| D2 | Dependency for the model | Add `scikit-learn` to `requirements.txt` (pin the version) | Selected |
| D3 | Live-demo recall target | At least 60% of fraud caught | Selected |
| D3 | Alert budget | 25% of transactions flagged for review | Selected |
| D4 | How rules are combined with the model | Rules become features of the model; one ranking; reason codes from rules that fired | Selected |
| D5 | Data split | 60% train, 20% validation, 20% test; split by `card_token`, stratified by label; split file saved before any rule is written; rules designed from training data only | Selected |
| D6 | Model type | Logistic regression; gradient boosting only if logistic regression misses the target on validation | Selected |

## Rules that follow from these decisions

- The test set is used once, for the final report. No rule, threshold, or model choice is made from test results.
- Recall is reported on the test set with counts, not on the live feed (the live feed is unlabelled).
- The 25% budget must be checked against measured test-set precision. At 25% the 60% recall target needs about 72% precision. If the measured precision is lower, the result is reported as a miss; the budget or target is not changed after seeing the test set.
- Label columns (`gt_fraud`, `gt_ring_id`) and `txn_id` are never model features.

## Still to build (in order)

1. Frozen split file, saved before any rule is written. **Done 2026-12-15:** `database/ml/split_v1.json` (hash in `split_v1.sha256`). Train 600 rows (180 fraud), validation 200 (60), test 200 (60); no card in two sets.
2. Rules, designed from the training split only. **Done 2026-12-16:** `rules_v1`, four rules, thresholds set on training rows only (fire rate at most 5%), frozen in `database/ml/rules_v1.json`. Features are `features_v1`, 15 features, leakage-tested.
3. Logistic regression on rules plus permitted features, validated on the validation split.
4. Scores written to the `scores` table with rule and model versions.
5. Test-set report: precision and recall at 25%, with counts.
