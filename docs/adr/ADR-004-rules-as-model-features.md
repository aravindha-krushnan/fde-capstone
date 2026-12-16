# ADR-004: Use rule hits as model features

**Status:** Accepted (selected by the project owner, 2026-12-15)

## Context

The system combines hand-written signals, such as an IP address shared by many cards, with a learned fraud model. Analysts need one ranking and reason codes for each transaction.

## Options considered

1. Encode each rule as a binary feature; let the model learn a weight for each rule and produce one score.
2. Score with the model, then move any transaction with a rule hit to the top of the list outside the model.

## Decision

Encode rule hits as binary features of the model. Produce one ranking and reason codes from the rule hits and model contributions.

**Note (2026-12-16): rules are optional model features, and no binary rule features are currently active.** Under ADR-007, `rules_v2` was selected on training rows only, and no candidate passed the criteria. The raw IP and device counts are kept as model features, and the binary rules that duplicated them were removed. `rules_v2` is therefore empty, and `model_v2` uses the 15 features alone. The mechanism stays in place: a rule that passes the criteria in a future version enters the model as a 0/1 feature without other changes. The earlier version (`rules_v1`, `model_v1`) is archived for audit in `database/ml/archive/`.

## Trade-offs

- **Benefits:** Analysts see one ranked list and one explanation. The model learns rule weights from training data and can learn interactions between rules and other signals.
- **Costs:** Other signals can outweigh a rule, so this approach cannot guarantee that a rule always raises an alert. Rules become part of the model; changing a rule requires retraining and versioning it with the model.
- **Data discipline:** Rules written using data later used for evaluation would inflate results. Define rules from the training split only (see ADR-005).

**Revisit if:** A rule must always trigger an alert, such as a sanctions-style hard stop. Put that rule outside the model so it can guarantee an alert. No such rule is currently planned.
