Written for: the project owner and reviewers, as evidence for Requirement 1 item R4 (dispute reason-code classifier), 2026-12-16.

# W4: reason-code classifier accuracy

Command (read-only, analyst scope, from `data-pipeline/`):

```
PYTHONPATH=. python scripts/measure_classifier.py ../database/copilot.sqlite3 ../database/copilot-evidence-v2.sqlite3
```

The script runs `classify_dispute` on every dispute and compares the suggestion with the recorded reason code. An `unclassified` answer counts as an abstention, not as a wrong answer.

## Results

| Database | Disputes | Correct | Abstained (`unclassified`) | Wrong | Accuracy | Accuracy when it answers |
|---|---|---|---|---|---|---|
| `copilot.sqlite3` (original seed) | 50 | 0 | 50 | 0 | 0% | n/a (no answers) |
| `copilot-evidence-v2.sqlite3` (v2 revision) | 50 | 50 | 0 | 0 | 100% | 100% |

Per-code recall and precision on v2 are 1.0 for all four codes (`goods_not_received` 8, `service_not_provided` 12, `fraudulent_transaction` 17, `duplicate_processing` 13).

## How to read these numbers

- **Seed: the classifier abstains on every dispute.** The seed's evidence chunks do not contain the reason-specific wording, so the classifier states that it cannot classify. This is the required behaviour when evidence is missing, and it is a real miss for accuracy: the classifier cannot recover the code from this seed's evidence.
- **v2: 100% is not an accuracy claim.** The cue lists in `data_pipeline/drafting/reason_classifier.py` were written by reading the seed's wording, and the v2 revision was written to contain the same kind of wording. The classifier and the fixture share their author's vocabulary, so the result is circular. It shows that the pipeline runs end to end, not that it generalises.
- **No held-out set exists yet.** Accuracy on real disputes is unknown. A held-out set would need disputes whose evidence was written independently of the cue lists. That set does not exist in this project, and creating one is an owner decision (see Next steps).

## What is not done

- `REQUIRED_EVIDENCE` (the required evidence per reason code) is still a proposal in code and has not been approved by the owner. See `docs/todo.md`.
- No cue tuning was done. The classifier was not changed after measuring.

## Next steps

1. Owner: approve a held-out labelled set for the classifier, with evidence written independently of the cue lists.
2. Owner: review `REQUIRED_EVIDENCE` and either approve it (new ADR) or keep it marked as a proposal.
