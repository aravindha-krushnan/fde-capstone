# Architecture Decision Records

This directory contains the project's Architecture Decision Records. Each ADR records its context, options considered, decision, and trade-offs, as required by the project brief.

## Decisions

| ID | Decision | Status |
|---|---|---|
| [ADR-001](./ADR-001-score-storage.md) | Where fraud scores are stored | Accepted |
| [ADR-002](./ADR-002-scikit-learn.md) | Whether to add scikit-learn | Accepted |
| [ADR-003](./ADR-003-alert-budget-and-recall-target.md) | Alert budget and recall target | Accepted; validate against measured results |
| [ADR-004](./ADR-004-rules-as-model-features.md) | How rules contribute to fraud scoring | Accepted; note (2026-12-16): rules are optional and none are active |
| [ADR-005](./ADR-005-data-split.md) | Train, validation, and test split | Accepted |
| [ADR-006](./ADR-006-model-type.md) | Initial model type | Accepted |
| [ADR-007](./ADR-007-rule-selection.md) | How the fraud rules were selected (test-set influence disclosed) | Accepted (2026-12-16): rules re-selected on training rows; none qualified; option A (empty `rules_v2`, 15-feature model) |
| [ADR-010](./ADR-010-privileged-action-workflow.md) | How privileged actions are approved, simulated, verified and audited | Accepted (2026-12-16): built with a local simulator; actors declared, not authenticated |
| [ADR-011](./ADR-011-llm-drafting-with-deterministic-checks.md) | How the LLM is used for dispute drafting, and its checks | Accepted (2026-12-16) by the owner: built; live run withheld the letter on the seed |
| [ADR-012](./ADR-012-copilot-api-and-chat.md) | Copilot API, chat routing and case memory (standard library transport) | Accepted (2026-12-16): built and tested; sessions not authenticated |
| [ADR-013](./ADR-013-hybrid-retrieval-local-vectors.md) | Hybrid retrieval with a local vector index, and no keyword fallback | Accepted (2026-12-16): built; vector quality not measured |

Accepted means the project owner selected the decision. It does not imply the feature is implemented or verified. Implementation status is tracked separately in [ml_decisions.md](../ml_decisions.md) and [todo.md](../todo.md).

## Review notes

- **Why is the recall target 60%, not the brief's 80%?** The 60% target is the project owner's target for this prototype's live demonstration. Any measured result is reported with counts; the brief's production target is not claimed as met.
- **Why is the alert budget 25%?** At this dataset's 30% fraud rate, it leaves room for imperfect precision while making the selected 60% recall target achievable in principle. The measured result must still be checked.
- **Can recall be measured in the live feed?** No. The live feed is unlabelled. Recall is evaluated offline on the held-out test set.
- **Why use a model with rules instead of rules alone?** The model can learn how rule hits combine with other signals, while producing one ranked list.
- **Why split by card?** Transactions for a card stay in one set, reducing the chance that the model appears to perform well by memorising cards seen during training.
- **Is the synthetic data realistic?** No. The 30% fraud rate and clear synthetic rings are useful for demonstrating the pipeline, not for claiming real-world fraud performance.
- **Was the test set explored?** Exploratory statistics included all rows during design. The test set was not used to choose rules, thresholds, or the model; see [ml_understanding.md](../ml_understanding.md).
- **Why store scores in a separate table?** It preserves previous scoring results so versions can be compared and audited.
- **Why scikit-learn?** It provides a tested implementation and less code to maintain. The version should be pinned for reproducibility.
