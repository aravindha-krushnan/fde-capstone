# ADR-007: How the fraud rules were selected

**Status:** Open. The project owner has not yet chosen between the options below. The current code uses `rules_v1` (option 1).

## Context

Phase 3 of the scoring plan defines four hand-written rules (`rules_v1`): amount far above the customer's normal, device shared by many cards, IP shared by many cards, and card repeat within an hour. Their thresholds are learned from the training split only, as ADR-004 and ADR-005 require.

The choice of which rules to write was not made from training data alone. During design, exploratory statistics were printed over all 1,000 seed transactions, including the test set. Those statistics showed that each synthetic ring used one IP address and about three devices. The device and IP rules were chosen partly because of that pattern.

The card-repeat rule fires on only 0.2% of training rows. It was included because it was one of the features already built, not because training data supported it. The 5% fire-rate cap used to set thresholds was also a design choice, not something the data required.

Consequence: the test set influenced the choice of rules, not just the thresholds. This weakens the claim that the test set is untouched. It does not affect the thresholds, which are learned from training rows only.

## Options considered

1. **Keep `rules_v1` and record the disclosure.** The rules and thresholds stay frozen. The docs state that the rule choice used full-dataset ring statistics. Quickest route. The final test result carries this caveat.
2. **Re-select rules from training data only.** Delete `rules_v1` and its hash. Choose rules from statistics on the training split alone, freeze them as `rules_v2`, and record the change here. The test set is then used only for the final report. Costs a rebuild of the rule and model steps, which have not started yet.

## Decision

Pending the project owner's choice.

## Trade-offs

- **Option 1:** Benefit: no rework, and the decision and its limit are stated openly. Cost: the reported test result cannot be presented as a clean out-of-sample estimate of the rule choice. A reviewer may point out that the rules were shaped by the test data.
- **Option 2:** Benefit: the evaluation is clean and easier to defend in review. Cost: some rework, and the rules may end up different from the ones already frozen. Because the model is not yet fitted, the cost is low now and rises later.

**Recommendation:** Option 2, while nothing downstream depends on `rules_v1`.

**Revisit if:** A new, independent labelled sample becomes available. That would allow the rules to be checked on data that influenced none of the design choices.

## Related

- [ADR-004](./ADR-004-rules-as-model-features.md): rules as model features.
- [ADR-005](./ADR-005-data-split.md): the split and its known limitation.
- `docs/ml_understanding.md`: plain-language disclosure of the exploratory statistics.
