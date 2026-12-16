Written for: the project owner and reviewers, as evidence of what the live drafting step did on the seed.

# Live drafting run (2026-12-16)

Run on copies of `database/copilot.sqlite3`. The committed database was not changed. Model: the `LLM_MODEL` value from `.env`. Provider: OpenAI. Input: the two authorised excerpts for DISP-0000024 (the only complete dispute in the seed), with the reason code and no amounts or identifiers beyond the excerpts themselves.

| Run | Status | Model's note (verbatim) |
|---|---|---|
| 1 | `insufficient_relevance` | "The excerpts do not show that the payment was processed more than once." |
| 2 | `insufficient_relevance` | "The excerpts do not indicate that the transaction was processed more than once." |

Both runs withheld the letter, which is the correct outcome. The complaint asks about payment status. The merchant document says the order was fulfilled and delivered. Neither shows a duplicate charge, and the reason code is duplicate_processing.

Earlier attempts, for the record:

- An attempt returned `llm_unavailable` with BadRequestError. The cause was the request format, not the model: JSON output requires the word "json" in the input. Fixed in `service._build_input`. A probe with a trivial prompt confirmed the model name works.

## Counts (seed, 50 disputes)

- Drafted letters: 0.
- Insufficient (no model call, deterministic): 49.
- Insufficient relevance (model call, both runs): 1 dispute, 2 runs, stable.
- Brief target: at least two cited representment letters. **Not met.** The seed has one complete dispute, and the model did not judge it relevant.
- Citation faithfulness: not measurable here (no letters). The check is tested with a fake model (see `tests/test_drafting.py`).

## What this does not show

- A drafted letter from a live run. The mechanics are tested with a fake model only.
- Quality of the argument. No letter exists to judge; LLM-as-judge is not built.
