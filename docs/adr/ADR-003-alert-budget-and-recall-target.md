# ADR-003: Set the prototype alert budget and recall target

**Status:** Accepted (selected by the project owner, 2026-12-15); verify against measured test-set results.

## Context

The brief states a production fraud-recall target of at least 80% at an agreed alert budget. For the prototype demonstration, the project owner selected a 60% recall target. The synthetic seed has 1,000 transactions, including 300 fraud cases, and the alert budget is the share of transactions sent for analyst review.

## Options considered

- **5% budget:** At most 17% recall on the seed, even with perfect precision. Rejected as insufficient for the selected target.
- **10% budget:** At most 33% recall. Rejected as insufficient for the selected target.
- **18% budget:** The theoretical minimum for 60% recall with perfect precision. This requires every alert to be fraud.
- **25% budget:** Leaves room for imperfect precision while retaining a path to 60% recall.
- **30% budget:** Could catch every fraud case in principle, but would produce an alert list as large as the fraud population.

## Decision

Use a 60% recall target and a 25% alert budget for the prototype evaluation. Treat both as selected targets, not as achieved results. Check performance on the held-out test set and report the measured outcome with counts.

The arithmetic is: 300 fraud cases at 60% recall means catching 180. At an 18% budget (180 alerts), that requires 100% precision. At a 25% budget (250 alerts), the required precision is 72%. On the 200-row test set with about 60 fraud cases, a 25% budget gives 50 alerts; catching 36 fraud cases (60% recall) also requires 72% precision.

## Trade-offs

- **Benefits:** A 25% budget leaves more room for false positives than the theoretical 18% minimum while keeping the target measurable.
- **Costs:** Reviewing 25% of transactions is far more analyst work than a real fraud team would accept. The synthetic data's 30% fraud rate makes this budget unsuitable for direct transfer to real-world rates.
- **Measurement limit:** The live feed has no labels, so recall cannot be measured during the live demonstration. Measure recall offline on the held-out test set; show the counts and describe the result plainly.

**Revisit if:** Measured precision at the 25% budget is below 72%, meaning the selected recall target is not reached. Report the miss; do not tune the budget or target against test-set results.

## Results (measured 2026-12-16)

Model `model_v2`, rules `rules_v2` (no active rules), split `split_v1`. Test set used once: `python -m data_pipeline evaluate --split test --final`.

| Split | Budget | Alerts | Fraud caught | Precision | Recall |
|---|---|---|---|---|---|
| Test (headline) | 25% | 50 | 40 of 60 | 80.0% | 66.7% |
| Test | 10% | 20 | 17 of 60 | 85.0% | 28.3% |
| Test | 20% | 40 | 34 of 60 | 85.0% | 56.7% |
| Test | 30% | 60 | 45 of 60 | 75.0% | 75.0% |
| Validation (reference) | 25% | 50 | 44 of 60 | 88.0% | 73.3% |

At the 25% budget, the 60% recall target is met on the test set (66.7%, 40 of 60). Precision is 80.0%, above the 72% needed. The target is met, so this is not reported as a miss.

Ring coverage at 25% (test): RING-001 16 of 24 members, RING-002 10 of 16, RING-003 14 of 20.

Every flagged transaction carries at least one reason code (50 of 50).

Limits: the seed is synthetic, with about 30% fraud and unusually easy rings. The 200-row test set has 60 fraud cases, so one fraud case moves recall by about 1.7 points. The test result is a single measurement; the test split is now spent and a rerun is logged, not hidden.
