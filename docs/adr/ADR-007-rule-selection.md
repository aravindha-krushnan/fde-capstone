# ADR-007: How the fraud rules were selected

**Status:** Accepted (option 2, selected by the project owner, 2026-12-16). `rules_v1` and `model_v1` are archived as superseded. The replacement is `rules_v2` and `model_v2`.

## Context

Phase 3 of the scoring plan defines four hand-written rules (`rules_v1`): amount far above the customer's normal, device shared by many cards, IP shared by many cards, and card repeat within an hour. Their thresholds are learned from the training split only, as ADR-004 and ADR-005 require.

The choice of which rules to write was not made from training data alone. During design, exploratory statistics were printed over all 1,000 seed transactions, including the test set. Those statistics showed that each synthetic ring used one IP address and about three devices. The device and IP rules were chosen partly because of that pattern.

The card-repeat rule fires on only 0.2% of training rows. It was included because it was one of the features already built, not because training data supported it. The 5% fire-rate cap used to set thresholds was also a design choice, not something the data required.

Consequence: the test set influenced the choice of rules, not just the thresholds. This weakens the claim that the test set is untouched. It does not affect the thresholds, which are learned from training rows only.

## Options considered

1. **Keep `rules_v1` and record the disclosure.** The rules and thresholds stay frozen. The docs state that the rule choice used full-dataset ring statistics. Quickest route. The final test result carries this caveat.
2. **Re-select rules from training data only.** Delete `rules_v1` and its hash. Choose rules from statistics on the training split alone, freeze them as `rules_v2`, and record the change here. The test set is then used only for the final report. Costs a rebuild of the rule and model steps, which have not started yet.

## Decision

Option 2, with one further change chosen by the owner:

1. **Re-select rules from training rows only.** Candidate rules are judged on the training split alone. Test and validation rows are not used for any selection.
2. **Keep the raw IP and device counts as model features.** Remove the binary rules that duplicate them (`device_shared_by_many_cards` and `ip_shared_by_many_cards`). The counts carry more information ("how many cards used this IP"); a binary rule only says whether a threshold was crossed. Keeping both produced duplicate signals and negative rule weights.

**Selection criteria, fixed before the training statistics were computed:**

- A candidate's fire rate on training rows is at most 5%. Its threshold is the smallest value that meets the cap.
- A candidate must fire on at least 20 training rows, so its statistics are not based on a handful of cases.
- Among training rows where it fires, the fraud rate must be at least twice the training base rate (30%, so at least 60%).
- Candidates whose feature is a raw count already in the model are excluded (decision 2 above).

**Outcome of the selection run (training rows only, 600 rows, 180 fraud, base rate 30%):**

| Candidate | Fired (train) | Fraud among fired | Precision (lift) | Result |
|---|---:|---:|---:|---|
| Amount above customer normal | 30 | 9 | 30% (1.0×) | Dropped: fraud rate below 60% |
| Device shared by many cards | 12 | 8 | 67% (2.2×) | Dropped: fired on fewer than 20 rows, and duplicates the raw device count |
| IP shared by many cards | 21 | 18 | 86% (2.9×) | Dropped: duplicates the raw IP count (decision 2) |
| Card repeat within an hour | 1 | 0 | 0% | Dropped: fired on fewer than 20 rows |

**Result: no candidate passes the criteria, so `rules_v2` would contain no rules.** The model would then use the 15 features alone.

The IP rule has the strongest training signal, but it is the duplicate that decision 2 removes. The device rule passes the lift test but not the minimum-count test. The criteria were fixed before this run, so they have not been changed to fit the result.

**Consequences to decide before building `rules_v2`:**

- **A. Accept an empty rule set.** Build `rules_v2` with no rules and refit the model on the 15 features. ADR-004 ("rules as model features") would then have no rules in use, and it needs a companion note. This keeps the pre-registered criteria as they are.
- **B. Keep the IP rule and drop the raw IP count.** This passes all criteria except the duplicate exclusion, and it reverses decision 2 for IP only.
- **C. Change the criteria.** Not recommended: this would be a choice made after seeing the training results.

**Owner decision (2026-12-16): option A.** Build `rules_v2` with no rules, and refit the model on the 15 raw features. ADR-004 has a note to match.

**Built:**

- `database/ml/rules_v2.json` (+ hash): the full selection report and an empty active rule list. `verify_rules` re-runs the selection from the training split.
- `database/ml/model_v2.json` (+ hash): logistic regression on the 15 features. C = 1.0 was chosen on validation log loss.
- `rules_v1` and `model_v1` are archived in `database/ml/archive/` for audit. They are not deleted.

**Validation (reporting only; the test set is untouched):** log loss 0.3119. At the 25% budget, 44 of 60 validation fraud are caught (recall 73.3%, precision 88%). This matches the earlier model, and the two negative rule weights are gone.

**Code note:** a candidate that cannot meet the fire cap is now dropped and reported, rather than stopping the run. This does not change the seed result.

## Trade-offs

- **Option 1:** Benefit: no rework, and the decision and its limit are stated openly. Cost: the reported test result cannot be presented as a clean out-of-sample estimate of the rule choice. A reviewer may point out that the rules were shaped by the test data.
- **Option 2:** Benefit: the evaluation is clean and easier to defend in review. Cost: some rework, and the rules may end up different from the ones already frozen. Because the model is not yet fitted, the cost is low now and rises later.

**Recommendation:** Option 2, while nothing downstream depends on `rules_v1`.

**Revisit if:** A new, independent labelled sample becomes available. That would allow the rules to be checked on data that influenced none of the design choices.

## Related

- [ADR-014](./ADR-014-rules-v3-and-model-v3-on-split-v2.md): the same criteria applied to `split_v2` (rules_v3, model_v3). Its outcome is also empty.
- [ADR-004](./ADR-004-rules-as-model-features.md): rules as model features.
- [ADR-005](./ADR-005-data-split.md): the split and its known limitation.
- `docs/ml_understanding.md`: plain-language disclosure of the exploratory statistics.
