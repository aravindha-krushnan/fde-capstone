# ADR-006: Start with logistic regression

**Status:** Accepted (selected by the project owner, 2026-12-15)

## Context

The prototype needs a fraud model that can be evaluated on the fixed split and explained to reviewers and analysts. Reason codes should be straightforward to derive from the model.

## Options considered

- Logistic regression: simple, fast, and its weights can be inspected to produce reason codes.
- Gradient boosting with trees: may achieve higher accuracy on tabular data, but is harder to explain.

## Decision

Start with logistic regression. Consider gradient boosting only if logistic regression misses the target on the validation set.

## Trade-offs

- **Benefits:** Logistic regression is easier to explain and defend, with inspectable weights.
- **Costs:** Gradient boosting may score higher on tabular data, but its reason codes are less direct.
- **Evaluation discipline:** Judge either choice against validation results, not test results.

**Revisit if:** Validation shows logistic regression misses the target. Any alternative must be evaluated without using the test set to select it.
