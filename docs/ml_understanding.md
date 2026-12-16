# ML understanding: fraud scoring

Written for: the project owner, to understand the machine-learning part before implementation. Nothing here is built yet. Numbers come from the seed database as checked on 2026-12-15.

## 1. The problem in one paragraph

Card and payment transactions arrive continuously. Most are legitimate. A few are fraud. An analyst can only review a limited number of them each day. The scoring step gives every transaction a risk score and a list of reasons, so the analyst sees the riskiest ones first. The copilot never blocks anything on its own. A person decides what happens next (requirement FR-09 and the README's "no autonomous decisions" rule).

So the ML question is: **given only what we know about a transaction when it happens, how well can we rank transactions so that the fraud ones land in the top of the list?**

## 2. Terms used in this project

| Term | Plain meaning |
|---|---|
| **Feature** | A number or category the model is allowed to read, for example amount, payment method, or how many transactions a card made in the last hour. |
| **Label** | The known answer for a row, here `gt_fraud` (1 = fraud, 0 = not) and `gt_ring_id`. The generator writes these. The model learns from them during training and must never see them as inputs. |
| **Training set** | Rows the model learns from. |
| **Validation set** | Rows used to pick settings such as rule thresholds and model type. Looked at many times. |
| **Test set** | Rows held back and used once, at the end, to report the result. Never used to make any choice. |
| **Score** | A number per transaction. Higher means more suspicious. |
| **Alert budget** | How many transactions get flagged for an analyst to review. Explained in section 6. |
| **Precision** | Of the flagged transactions, the fraction that really are fraud. |
| **Recall** | Of all the real fraud, the fraction that got flagged. |
| **Leakage** | Accidentally giving the model information it would not have at prediction time, such as the label or an ID that encodes the label. This makes results look better than they are. |
| **Reason codes** | Short text tags explaining why a score is high, such as `HIGH_AMOUNT` or `SHARED_IP_MANY_CARDS`. Required for every score (FR-06). |

## 3. The method we plan to use

Two parts, combined:

1. **Rules.** A handful of hand-written checks, each with a version number and a reason code. Example: "this IP has been used by more than K different cards in the last 24 hours." Rules are easy to explain to an analyst and cheap to run.
2. **A classical machine-learning model: logistic regression.** It takes the permitted features and outputs a probability-like score between 0 and 1. It is simple, fast, and its weights can be inspected to explain a score. Gradient boosting (a tree-based model) is the fallback if logistic regression performs poorly. The brief asks for "a classical ML model" (FR-05), so neither option needs deep learning.

How they combine (proposed): rules that fire add their reason codes. The final ranking uses the model score, with any rule hit raising a transaction's position. This is a design choice; section 9 lists it as a decision for you.

Why not an LLM for scoring: the requirements say scoring must not depend on an LLM (FR-09, SEC-01). The LLM is only for analyst help later.

## 4. What the labels are

All 1,000 rows of the seed have labels. They come from the synthetic generator, which decided them when it created the data.

| Group | Rows | Label | Notes |
|---|---:|---|---|
| Ring RING-001 | 100 | fraud (`gt_fraud = 1`) | Transaction IDs TXN-0000001 to TXN-0000100 |
| Ring RING-002 | 100 | fraud | Transaction IDs TXN-0000101 to TXN-0000200 |
| Ring RING-003 | 100 | fraud | Transaction IDs TXN-0000201 to TXN-0000300 |
| Legitimate | 700 | not fraud (`gt_fraud = 0`) | Transaction IDs TXN-0000301 to TXN-0001000 |

**Total: 300 fraud, 700 legitimate, so 30% fraud.** Real card fraud is far rarer, often well under 1%. The 30% rate is a teaching convenience, and it changes what the numbers mean (see section 6).

Important caveats about the labels:

- **The labels describe the generator's patterns, not real fraud.** A score that finds RING-001 to RING-003 shows the model learned what the generator built, not that it would catch fraud in a bank.
- **The rings are very obvious in the data.** Each ring uses one IP address, about three devices, and about 95 cards. A simple rule would catch them. This makes the task look easier than it would be in practice.
- **Two columns leak the answer and must be excluded from features:** `gt_fraud`, `gt_ring_id`.
- **`txn_id` also leaks the answer.** Fraud rows are exactly the IDs 1 to 300, and legitimate rows are 301 to 1000. A model that sees the ID number would score perfectly without learning anything. `txn_id` must not be a feature. The same check applies to any other column that is ordered by label; the leakage test will check this.
- **Live events are unlabelled.** The live feed (`LIVE-` IDs) carries `gt_fraud = NULL`. These rows can be scored, but they are never used for training or evaluation.

## 5. Which columns the model may use

Allowed for the model (inputs at the time the transaction happens):

- `amount`, `currency`, `payment_method`, `timestamp` (for hour of day and for counting recent activity).
- `bin`, `last4`: permitted analysis values (SEC-02).
- `merchant_id`, `customer_id`, `device_id`, `ip`: these are pseudonyms and tokens, so they can be used to count links, for example "how many cards used this device".
- Counts and aggregates computed from earlier transactions, such as the number of transactions per card in the last hour.

Not allowed:

- `gt_fraud`, `gt_ring_id`: labels.
- `txn_id`: leaks the label through its numbering (section 4).
- `card_token`: use only as a key for grouping, never as a numeric input.
- `fraud_score`, `reason_codes` (stored columns): these are outputs of scoring, not inputs.
- Anything derived from the future. A feature for a transaction may only use transactions that happened before it.

## 6. What "top 5%" means, and why it matters

Ranking all transactions by score, then flagging the top 5%, means flagging the 5% with the highest scores. With 1,000 transactions, that is 50 alerts.

This choice matters more than it first appears. The test set has 300 fraud out of 1,000. Flagging 50 transactions can find at most 50 fraud, so **recall cannot exceed 50 / 300 = 17%**, no matter how good the model is. My earlier suggestion of 5% would have made the target in the requirements (at least 80% fraud recall at the agreed budget, section 10 of `requirements.md`) impossible on this data.

The budget should come from **how many alerts the analyst team can review**, not from the fraud rate. Since we have no real team to ask, the practical approach is to report precision and recall at several budgets (for example 5%, 10%, 20%, 30%) and then pick one as the stated budget, with a reason. This is a decision for you (section 9).

## 7. How the data is split for training and testing

Proposed split, using the 1,000 seed rows:

| Set | Share | Rows (approx.) | Used for |
|---|---:|---:|---|
| Training | 60% | 600 | Fit the model and the rule thresholds. |
| Validation | 20% | 200 | Compare model types and tune settings. |
| **Test** | **20%** | **200** | Report the final numbers, once, at the end. |

Rules for the split:

- **Split by card, not by row.** All transactions for a given `card_token` go into the same set. Otherwise the model sees a card during training and then again in testing, which flatters the result. Check: 129 card tokens appear in both fraud and legitimate rows, so a card-based split has to keep each card's rows together, even when they mix labels.
- **Keep the class balance similar in each set** (stratified), so each set has roughly 30% fraud.
- **The test set is untouched until the end.** Nothing about rules, thresholds, or model type may be chosen by looking at test results.

**An honest disclosure:** while checking the data for this document, I printed ring-level statistics (IP counts, device counts, card counts, ID ranges) over all 1,000 rows, including what would become the test set. Those statistics shaped the design (for example, the rule "IP shared by many cards"). To keep the test set clean, the split should be fixed and saved to a file before any rules are written, and the rule design should be based on the training set. The test set is still clean in the sense that no test result has been seen, but the data has been looked at. I am flagging this so you can judge how much weight the final number deserves.

**Size warning:** the test set has about 60 fraud rows. With that few, a single transaction changes recall by about 1.7 percentage points, so results are noisy. We should report the count next to every percentage, for example "recall 0.80 (48 of 60)", and avoid claiming small differences between models.

## 8. How we will measure success

- **Precision and recall at the chosen alert budget**, on the test set (EV-01).
- **Ring detection:** how many of the three rings are caught, and how many of their transactions are in the top of the list (EV-02).
- **Reason codes:** every flagged transaction has at least one reason, or the model score is explained by its features (FR-06).
- **Leakage check:** a test that fails if any label or `txn_id` reaches the feature matrix.
- **Independence check:** scoring works with no LLM and no network (FR-09).

The brief's production targets (80% recall at budget, 90% evidence completeness) are targets. Whatever the results are, we report them as measured on synthetic data, not as achieved production performance.

## 9. Decisions still open

1. **Alert budget:** which share of transactions to flag, and why. Suggestion: report several budgets and state one with its reason.
2. **Split:** 60/20/20 split by card, as proposed, or another ratio.
3. **Combining rules and model:** rule hits raise the position, or the rules become features of the model. Suggestion: rules as features plus reason codes, so there is one ranking.
4. **Model:** logistic regression first, with gradient boosting as the fallback.
5. **Where scores go:** a new `scores` table (agreed).
6. **Dependency:** add `scikit-learn` to `requirements.txt` (agreed).

## 10. Things you may not have noticed

- **The database has changed since my last check.** It now holds only the 1,000 seed transactions, with no live events and no live cursor metadata. The git history also shows a different latest commit, `d147642 initial ocr`. Earlier I reported 2,532 transactions and 1,532 live events. Please confirm this is what you intended before we build on it.
- **The live feed is not training data.** It is useful for testing that scoring works on new transactions, but it has no labels.
- **Ring IDs are contiguous**, which is how the generator built them. A real system would never see that, so the model should not be allowed to lean on it.
- **The seed is small.** One thousand rows is enough to demonstrate the method, but a model's numbers on it can swing a lot with the split. Repeating the split several times and reporting the spread would make the results more trustworthy. That is a reasonable addition once the first version works.
- **There are no real customer histories.** Features like "usual amount for this customer" depend on earlier transactions for that customer. Early transactions in the data have little history, so those features will be weaker near the start of the period.

## 11. Glossary of the short forms

- **ML:** machine learning.
- **EV-01, EV-02, FR-05, FR-06, FR-09, SEC-01, SEC-02:** requirement IDs in `docs/requirements.md`.
- **Seed:** the fixed synthetic dataset in `seed_data/seed-small/`.
- **Silver:** the validated, masked tables in `database/copilot.sqlite3`.
