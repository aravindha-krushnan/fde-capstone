# Trade-offs and decisions log

Written for: the project owner, to explain and defend each design choice in the demo and the review panel.

The brief asks for at least five Architecture Decision Records (ADRs), each with context, options considered, the decision, and trade-offs (brief p. 6; rubric criterion 1 scores "trade-offs justified in ADRs"). This file is the working log for the ML and storage decisions. Each entry follows the ADR shape so it can be moved to `docs/adr/` later without rewriting.

Status key: **Selected** = chosen by the project owner. **Proposed** = recommended, not yet confirmed. **Open** = not decided.

---

## D1. Where fraud scores are stored

**Status:** Selected by the project owner, 2026-12-15.

**Context.** Scoring produces a score, a rule version, a model version, reason codes, and a timestamp for every transaction. The silver `transactions` table already has `fraud_score` and `reason_codes` columns, which are empty.

**Options considered.**
1. Fill the existing `fraud_score` and `reason_codes` columns.
2. Create a new `scores` table, one row per transaction per scoring run.

**Decision.** A new `scores` table.

**Trade-offs.**
- Gain: a rescore with a new model version does not overwrite the old result, so runs can be compared and audited. Scores are traceable to the exact rule and model versions (EV-08).
- Gain: the seed's `transactions` table stays a faithful copy of the source records. Scoring does not change source data.
- Cost: an extra join when reading the latest score, and one more table to migrate.

**What would change it.** If we only ever keep the latest score and never compare runs, filling the existing columns would be simpler.

---

## D2. Adding scikit-learn as a dependency

**Status:** Selected by the project owner, 2026-12-15.

**Context.** The ML model needs a tested implementation of logistic regression. The queue work used the standard library only.

**Options considered.**
1. Add scikit-learn.
2. Write logistic regression by hand using only the standard library.

**Decision.** Add scikit-learn to `requirements.txt`.

**Trade-offs.**
- Gain: a well-tested, widely used implementation. The reviewers can check it quickly. Less code for us to maintain.
- Cost: a large dependency. It changes the "standard library only" approach used for the queue, so the install is heavier.
- Cost: the model's exact numbers depend on the library version, so the version should be pinned to make results reproducible (EV-08).

**What would change it.** A hand-written model would be justified only if the install size or the dependency were a hard constraint. Nothing in the brief requires that.

---

## D3. Alert budget and recall target

**Status:** Selected by the project owner, 2026-12-15 (recall target 60%, budget 25%). The budget is to be re-checked against measured test-set precision.

**Context.** The brief asks for fraud recall of at least 80% at the agreed alert budget (brief p. 6). The owner wants at least 60% of fraud caught in the live demo. An alert budget is the share of transactions flagged for an analyst to review.

**Options considered.**
- Budget 5%: at most 17% recall on the seed (50 of 300 fraud). Rejected: cannot reach the target.
- Budget 10%: at most 33% recall. Rejected: cannot reach the target.
- Budget 18%: the exact minimum for 60% recall with perfect precision. Possible only if every flagged transaction is fraud.
- Budget 25%: a margin of 7 points above the minimum, so the target is reachable with imperfect precision.
- Budget 30%: catches every fraud in principle, but the alert list is as long as the fraud itself.

**Decision.** Recall target 60%. Budget 25% (proposed).

**The arithmetic, so it can be defended.**
- Seed: 300 fraud of 1,000 transactions. 60% recall means catching 180 fraud.
- At 18% budget (180 alerts), precision would have to be 100%.
- At 25% budget (250 alerts), precision needs to be 72%.
- Test set: 200 transactions, about 60 fraud. At 25% budget (50 alerts), 60% recall means 36 fraud caught, so precision must reach 72%.

**Trade-offs.**
- Gain: the target is reachable with realistic precision.
- Cost: more analyst work. 25% of transactions is far more than a real fraud team would review. Real fraud rates are much lower, so a real budget would be much smaller.
- Cost: the synthetic data has 30% fraud. The budget is tuned to this data and does not transfer to real-world rates.

**Important for the demo.**
- The live feed has no labels, so **recall cannot be measured live**. The live demo shows the ranked list and the reason codes.
- Recall is measured on the held-out test set, offline, and reported with counts (for example "36 of 60 fraud caught, 50 alerts"). The demo must say this plainly.

**What would change it.** A measured precision below 72% on the test set means the 25% budget does not reach 60% recall. Then the budget must rise, the target must drop, or the model must improve. We report whichever happens; we do not adjust the test set to make it pass.

---

## D4. Rules as features of the model

**Status:** Selected by the project owner, 2026-12-15.

**Context.** The system has two kinds of signal: hand-written rules (for example "IP shared by many cards") and a learned model. They must produce one ranking and one set of reason codes.

**Options considered.**
- **Option A:** each rule becomes a 0/1 feature. The model learns one weight per rule and produces one score.
- **Option B:** the model produces a score. Any rule hit is then pushed to the top of the list, outside the model.

**Decision.** Option A.

**Trade-offs.**
- Gain: one ranking and one explanation. Analysts see a single list.
- Gain: the weights come from the training data, so a rule that adds nothing gets a low weight.
- Gain: the model can learn how rules interact with other signals.
- Cost: a rule can be outweighed by other signals. A rule that must always raise an alert cannot be guaranteed under Option A.
- Cost: rules become part of the model, so a change to a rule means retraining, and the rule must be versioned with the model.
- Cost: a rule written from the data it is later tested on would inflate results. The rules are written from the training split only (see D5).

**What would change it.** A rule that must always alert (for example, a sanctions-style hard stop) would sit outside the model, as Option B. None are planned yet.

---

## D5. Train, validation and test split

**Status:** Selected by the project owner, 2026-12-15.

**Context.** The results must be honest. The test set must not influence any choice.

**Options considered.**
1. Random split by row.
2. Split by card, so one card's transactions stay in one set.
3. Cross-validation over the whole dataset.

**Decision.** 60% training, 20% validation, 20% test, split by `card_token`, stratified by label. The split is written to a file before any rule is written, and rules are designed from the training set only.

**Trade-offs.**
- Gain: a card seen in training never appears in the test set, so the test result is not inflated by memorising cards.
- Gain: a fixed, saved split makes results reproducible (EV-08).
- Cost: 129 card tokens have transactions with both labels, so a card-level split keeps mixed cards together. This reduces how cleanly the sets separate.
- Cost: the test set has only about 60 fraud rows. A single transaction moves recall by about 1.7 points, so results carry noise. Report counts beside every percentage.
- Cost: the test set has already been seen in exploratory statistics during this design (ring IP and device counts). This is disclosed in `docs/ml_understanding.md`. The test set has not been used to choose anything.

**What would change it.** A larger dataset would allow repeated splits and a confidence range. Cross-validation is an option at that point.

---

## D6. Model type

**Status:** Selected by the project owner, 2026-12-15.

**Options considered.**
- Logistic regression: simple, fast, weights can be inspected for reason codes.
- Gradient boosting (tree-based): often more accurate on tabular data, harder to explain.

**Decision.** Logistic regression first. Gradient boosting only if logistic regression misses the target on the validation set.

**Trade-offs.** Logistic regression is easier to explain and defend. Gradient boosting may score higher but produces reason codes less directly. Either choice must be justified against the validation set, not the test set.

---

## Questions the panel may ask, with short answers

- **Why 60% and not 80%?** The brief's 80% recall target is for production. The owner set 60% for the live demo. We report what we measure.
- **Why is the budget 25%?** It is the smallest round budget that leaves room for imperfect precision while reaching 60% recall on the test set. Real fraud rates are much lower, and a real budget would be set from team capacity.
- **Can you measure recall live?** No. The live feed is unlabelled. We measure recall offline on the held-out test set and show the counts.
- **Why not just use the rules?** Rules are easy to explain but cannot learn how signals combine. The model weighs the rules against each other using training data.
- **Why split by card?** So the model cannot score well by remembering a card it has already seen.
- **Is the synthetic data realistic?** No. Rings are obvious, fraud is 30%, and the labels come from the generator. The results show that the pipeline and method work, not that they would catch fraud in a bank.
- **Did you look at the test set?** Exploratory statistics included all rows during design. The test set was not used to choose any rule, threshold, or model. This is stated openly in the ML doc.
- **Why store scores in a new table?** So results from different model or rule versions can be compared and audited.
- **Why scikit-learn?** A tested, widely used implementation. The cost is a larger install, and the version is pinned.
