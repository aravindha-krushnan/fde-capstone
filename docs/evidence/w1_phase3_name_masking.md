Written for: the project owner and reviewers, as the Phase 3 evidence for the customer-name masking gate (W1) in `docs/rules_v3_plan.md` (2026-12-16).

# W1 Phase 3: name masking measurement and sink checks

## What was measured

Two checks, run on the code at this commit (after the `Hello World` stoplist change described below).

1. **Rules on a labelled set** (`data-pipeline/scripts/measure_name_masking.py`). Groups:
   - names from the synthetic pool, in greetings, sign-offs and prose;
   - names held out of the pool (20 names not in `silver/names.py`), in greetings, sign-offs and prose;
   - non-name phrases that must not change (customer support, teams, products, gateways).
2. **Sinks on the v4 seed** (`seed-small-evidence-v4`). The seed was built into a separate database (`database/copilot-names-v4.sqlite3`, local and git-ignored), indexed, and every text value was scanned.

## Results: rules

| Group | Cases | Masked | Missed | Note |
|---|---:|---:|---:|---|
| Pool names, greeting | 30 | 30 | 0 | First name only; greeting becomes "Dear Customer," |
| Pool names, sign-off | 60 | 60 | 0 | Token |
| Pool names, prose | 60 | 60 | 0 | Token |
| Held-out names, greeting | 20 | 20 | 0 | Structural rule |
| Held-out names, sign-off | 20 | 20 | 0 | Structural rule |
| Held-out names, prose | 20 | 0 | 20 | **Known limit**: rules cover greetings and sign-offs only |
| Non-name phrases | 29 | 29 unchanged | 0 | Precision 100% |

- **In-scope recall: 190 of 190 (100%)**. In scope means pool names anywhere, and held-out names in greetings and sign-offs.
- **Known limit: held-out names in running prose are not caught** (0 of 20). A name outside the pool in an ordinary sentence will reach storage unmasked. This is the main residual risk for W1 and is recorded in the risk register (see below).

### One fix found by the measurement

The first run flagged `Hello World,` as a name (1 false positive out of 29 non-name cases). The fix was to add common non-name words to the stoplist (`World`, `Friend`, `Users`, `Members`, `Operations`, `Payments`, and similar). Positive cases don't contain these words, so recall did not change. After the fix, precision was 29 of 29.

Stoplist words are a stated limit: a real customer with one of these words as a name would not be masked in a greeting or sign-off.

## Results: sinks

Scan of the rebuilt `copilot-names-v4` database, with the final masking code:

| Sink | Values scanned | Pool full name | Canary | Greeting or sign-off name | Customer token |
|---|---:|---:|---:|---:|---:|
| All text values in all tables | 209,141 | 0 | 0 | 0 | present in complaints and index |
| `complaints.body_masked` (silver) | 100 rows | 0 | 0 | 0 | 100 rows |
| `search_fts` index content | 160 rows | 0 | 0 | 0 | 100 rows |

Index build: 160 chunks from 155 sources, as before the names change.

Scope of the sink check: silver and the search index were scanned directly. The drafting prompt and response, and the logs, were **not** exercised with a live model. Drafting calls `leak_findings` before it sends a prompt and before it stores a response, and `leak_findings` now reports `customer_name`. That gate is tested by the existing drafting tests (fake model), but no live run on this seed was made.

## Other results

- The rule change does not alter the evidence or policy documents in any seed: 0 of 167 documents changed across the three seeds, checked with the final code.
- Masking tests pass: 45 of 45 in `test_name_masking`, `test_opaque_identifiers`, `test_search_masking` and `test_seed_names_v4`.

## Limits and what this does not show

- Held-out names in running prose are not masked (0 of 20 in the set).
- The labelled set is synthetic and small (190 in-scope cases). The rules are tuned on the same pool they are measured on, for the pool groups; the held-out groups are the only independent check.
- A first name alone in running prose is not tokenised, by design.
- The greeting is replaced by "Dear Customer," and the first name is dropped, so a reader cannot link the greeting to the sign-off. This loses no information the pipeline uses.
- The build key used for the v4 database and the measurement was a local test key set in the environment. It is not stored in any file.

## Risk register entries to add (W1)

| Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|
| A name outside the pool appears in running prose and is stored unmasked | Medium | High (personal data in silver, index and prompts) | Greetings and sign-offs are masked; prose names only from the pool | Add a name detector (spaCy or Presidio) once a model can be installed; until then, review complaint text sampled from real data | Project owner |
| A real customer name matches a stoplist word and is not masked | Low | Medium | Stoplist kept short and listed in code | Review stoplist before real data is loaded | Project owner |
| Drafting prompt or response carries a name (not exercised live) | Low | High | `leak_findings` gate on prompts and responses | Run a live drafting pass on the v4 database and scan the stored prompts and responses | Project owner |

## Status

Phase 3 is complete for the rules and for silver and the index. The held-out prose limit is open. Phase 4 would be the live drafting check and the risk-register update; that is not started.
