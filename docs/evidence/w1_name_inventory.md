Written for: the project owner and reviewers, as the Phase 1 result for workstream W1 (customer-name masking) in `docs/rules_v3_plan.md` (2026-12-16).

# W1 Phase 1: inventory of customer names

Read-only inventory. No code, seed or artifact was changed.

## What was checked

| Source | Seed folder | Files | Result |
|---|---|---|---|
| Complaints (EML and TXT) | `seed_data/seed-small/source/complaints` | 50 | 0 greeting, sign-off or name-field lines |
| Complaints (EML and TXT) | `seed_data/seed-small-evidence-v2/source/complaints` | 100 | 0 greeting, sign-off or name-field lines |
| Complaints, evidence, disputes | `seed_data/seed-small-evidence-v3-5000/source` | all | 0 greeting, sign-off or name-field lines |
| Transactions and disputes (CSV headers) | `seed-small/source/*.csv` | 2 headers | No name column; only `customer_id` |
| Generator (`data_scripts_generator`, outside `archive/`) | `records.py`, `catalog.py` | n/a | Creates `customer_id` (`CUST-0000001` form) only; no person names are generated |

Patterns searched (case-insensitive): `Dear`, `Hello`, `Hi`, `Regards`, `Sincerely`, `Thanks,`, `Thank you,`, `Name:`, `customer name`, `full name`.

## Finding

**The seeds contain no customer names, so nothing unmasked currently reaches a sink.** The masking gap is real in the code (the gate has no person-name rules), but it cannot be shown in the data. A name-masking test against the current seeds would pass for the wrong reason.

The brief (Data Protection section) says the data includes customer names. The generator does not produce them, so the seeds do not meet that part of the brief.

## Consequence for the plan (W1)

W1 cannot pass its acceptance test until the data contains names. Options that keep the frozen artifacts valid:

1. **Add names in a new seed revision only.** The generator gains a customer-name field and writes names into complaint text and EML bodies. The output is a new revision (for example `seed-small-evidence-v4`). Existing seeds, `split_v1`, `split_v2`, `rules_v2`, `model_v2` and `test_evaluation` are not edited, because the seed fingerprints they depend on would change.
2. **Edit existing seeds.** Rejected. It breaks the seed fingerprints and the frozen split and model hashes.

Recommended: option 1. Its steps and tests go into the W1 plan once the owner approves the revision.

## Not yet decided

- Name pool: the generator should draw names from a fixed synthetic list (no real people), recorded in the manifest.
- Whether names also appear in dispute evidence documents, or only in complaints and emails.
- Whether canary names (test-only sensitive values) are seeded in the same revision.

Phase 2 of W1 (building the name list and rules) waits for these decisions.
