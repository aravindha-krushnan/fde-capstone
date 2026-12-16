Written for: the project owner and reviewers, as evidence of the live drafting run on the evidence-v2 revision and of the reason-code classifier.

# Live drafting and reason-code classifier, evidence-v2 (2026-12-16)

## Setup

- Database: `database/copilot-evidence-v2.sqlite3`, built from `seed_data/seed-small-evidence-v2` and indexed (160 chunks from 155 sources). The committed `copilot.sqlite3` was not changed.
- Model: `gpt-6-luna` (from `LLM_MODEL` in `.env`), OpenAI. Input: the authorised, masked excerpts for each dispute, through the existing leak gate and the drafting checks. This is the owner-accepted path in ADR-011.
- All 50 disputes were run through `draft_dispute(..., use_llm=True)` as an analyst.

## Outcome counts

| Status | Count | Meaning |
|---|---|---|
| `drafted` | 25 | Model judged the evidence relevant, and every claim passed the deterministic checks |
| `refused` | 22 | Claims did not cover every required evidence type for the reason code; no letter |
| `insufficient` | 3 | Required evidence missing before any model call |

The brief asks for at least two cited representment letters. **Met on evidence-v2 (25 letters). Not met on the original seed, which has one complete dispute that the model judged not relevant (see drafting_live_run.md).**

## Citation check

All 46 claims in the 25 drafts were checked. Each quote is a substring of text in the chunk it cites. The check is a substring test against the cited source's chunks, not a re-run of the drafting checks.

## What this does not show

- **Argument quality.** A letter that cites relevant text is not thereby a good letter. LLM-as-judge is not built.
- **Dates.** The letters' response due dates are before the dataset's as-of date (2026-12-16), so these disputes are already overdue. The letters are drafts for the analyst, not submissions.
- **Refusals are conservative.** 22 disputes were refused because the model's claims omitted a required evidence type. Whether the required types are right is not validated (`REQUIRED_EVIDENCE` is pending owner review).

## Reason-code classifier

`data_pipeline/drafting/reason_classifier.py` is deterministic. It matches cue phrases in the masked text the analyst may see, and returns `unclassified` when no cue matches or when two codes tie.

| Dataset | Agree with recorded code | Unclassified | Disagree |
|---|---|---|---|
| evidence-v2 (50 disputes) | 50 | 0 | 0 |
| original seed (50 disputes) | 0 | 50 | 0 |

**These numbers are optimistic.** The cue lists were written after reading the seed's wording, and the v2 evidence uses the same reason-specific phrasing, so the 50 of 50 is not evidence of general accuracy. On the original seed the classifier abstains everywhere, because its evidence carries no reason-specific text. Held-out evidence, written in other words, is needed before any accuracy claim.

Tests: `tests/test_reason_classifier.py` (9 tests: rules, abstention, ties, empty input, gateway scope, merchant refusal, chat routing).
