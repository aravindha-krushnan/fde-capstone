Written for: the project owner and reviewers, as the Phase 4 evidence for the live drafting pass on the names revision (W1), and the start of the risk register (2026-12-16).

# W1 Phase 4: live drafting pass with a leak scan

## What was run

- Database: `database/copilot-names-v4.sqlite3`, built from `seed_data/seed-small-evidence-v4` with the final masking code, and indexed. Local and git-ignored.
- Script: `data-pipeline/scripts/live_drafting_name_check.py`. It drafts every dispute as an analyst through `draft_dispute` with `use_llm=True`.
- Model: `gpt-6-luna` (from `LLM_MODEL` in `.env`), OpenAI. The inputs are the authorised, masked excerpts, through the existing drafting checks. This is the path accepted in ADR-011 and used in the earlier live runs.
- Scan: the wrapped model call kept each prompt and response in memory. Each prompt, response and stored draft (letter, claims, notes, missing) was scanned for pool names, the canary, and greeting or sign-off names, and with the existing leak gate. Only counts were printed. Prompts are not stored; the database keeps only their SHA-256.

## Results

| Measure | Result |
|---|---|
| Disputes drafted | 50 of 50 |
| Model calls | 50, with 0 errors |
| Draft outcomes | 21 drafted, 29 refused |
| Prompts scanned | 50: 0 pool names, 0 canary, 0 greeting or sign-off names, 0 leak-gate failures |
| Responses scanned | 50: 0 pool names, 0 canary, 0 greeting or sign-off names |
| Stored drafts scanned | 50: 0 pool names, 0 canary, 0 greeting or sign-off names |

## Whether the scan could have caught a name

A zero result only means something if names were in the inputs. Checked on the database:

- 51 complaints are linked to disputes. All 51 have their names masked to `CUSTOMER-TOKEN` values in silver, and all 51 greetings read "Dear Customer,". So the drafting inputs had name-bearing complaints before masking, and masking was the only thing between them and the prompts.
- The canary complaint `COMP-0000001` is not linked to any dispute. It never reached a prompt, so the canary count in this run says nothing about drafting. The pool-name count across 50 prompts does.
- The script did not count whether tokens appear inside the prompts. The claim that the tokens reached the prompts is therefore not measured. Only the absence of names is.

## Draft outcomes differ from the earlier run

The evidence-v2 run (`live_drafting_v2.md`) drafted 25 and refused 22 with 3 insufficient. This run drafted 21, refused 29, and had no insufficient cases. The model is not deterministic, and the database is different (5,000 transactions here, 1,000 there). The two counts are not a controlled comparison. Do not read the drop as a quality change.

## What this does not show

- Argument quality of the letters. LLM-as-judge is not built.
- Whether a name outside the pool, in running prose, would reach a prompt. The name rules do not catch that (see `w1_phase3_name_masking.md`, 0 of 20 held-out prose names). This run had no such names in its complaints, so it does not test that gap.
- Logs and traces. Only the in-memory prompts and responses, the stored drafts, and the database were scanned.

## Risk register

`docs/risk-register.md` is created with the W1 entries. It is not complete: the brief's other workstreams have not been entered yet.

## Status

Phase 4 is done for the live drafting check and the risk register's W1 entries. Open for W1: a name detector for names in prose, which is the main residual risk.
