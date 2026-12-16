# ADR-005: Split data by card for training, validation, and testing

**Status:** Accepted (selected by the project owner, 2026-12-15)

## Context

Evaluation should reflect performance on unseen cards. The test set must not influence rule, threshold, or model choices. The fixed synthetic dataset is small, so results should be reproducible and reported with counts.

## Options considered

1. Randomly split individual transaction rows.
2. Split by card so each card's transactions remain in one set.
3. Cross-validate across the whole dataset.

## Decision

Use a fixed 60% training, 20% validation, and 20% test split, grouped by `card_token` and stratified by label. Save the split before writing rules. Design rules from the training set only.

## Trade-offs

- **Benefits:** A card in training cannot also appear in the test set, reducing performance inflation from memorising cards. A saved split makes results reproducible (EV-08).
- **Costs:** 129 card tokens have transactions with both labels, so keeping each card together reduces how cleanly the sets separate. The test set has about 60 fraud rows; one transaction changes recall by about 1.7 percentage points, so report counts with percentages.
- **Known limitation:** Exploratory statistics during design included the full dataset, including the test set (for example, ring IP and device counts). This is disclosed in `docs/ml_understanding.md`. The test set was not used to choose thresholds or a model. It did influence the choice of rules; see [ADR-007](./ADR-007-rule-selection.md).

**Revisit if:** A larger dataset becomes available. Repeated splits and confidence ranges could then provide a more stable estimate.
