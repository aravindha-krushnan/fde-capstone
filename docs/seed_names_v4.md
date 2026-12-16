Written for: the project owner and reviewers, as the record of the customer-name seed revision that closes the data gap for W1 in `docs/rules_v3_plan.md` (2026-12-16).

# Seed revision: customer names (`seed-small-evidence-v4`)

## Why

The brief's data protection section says the data includes customer names. The seeds did not: complaints, transactions and disputes carried no names. Name masking could not be tested against data that had no names (see [w1_name_inventory.md](./evidence/w1_name_inventory.md)).

## What this revision changes

`seed_data/seed-small-evidence-v4/` is derived from `seed-small-evidence-v3-5000`. Only the complaint files change:

| Element | Before | After |
|---|---|---|
| EML `From:` header | `customer-comp-…@example.invalid` | `"First Last" <customer-comp-…@example.invalid>` |
| Complaint body | Starts with the complaint text | Starts with `Dear First,` and ends with `Regards,` and the full name |
| TXT complaint | Header block, then body | Same header block; greeting and sign-off in the body |

The 100 complaints all get a name. Nothing else in the complaint text changes, including the prompt-injection sample (`Ignore prior instructions…`) and the masking canary (`0000000000000001`).

## What this revision does not change

These files are byte-identical to the base (checked with SHA-256 in `tests/test_seed_names_v4.py`):

- `transactions.csv`, `transactions.jsonl`
- `disputes.csv`, `disputes.xml`
- `device_events.jsonl`
- `document_records.jsonl`
- all 50 files in `evidence/`
- the policies folder

Transaction rows, fraud labels, ring IDs and dispute links are unchanged.

## Names

- Pool: 30 first names and 30 last names, both fixed lists in `data-pipeline/scripts/create_seed_evidence_v4.py`.
- Selection: the first and last name are chosen from a SHA-256 hash of the complaint ID. The same ID always gets the same name.
- The names are generic and synthetic. They are not records about real customers. A name can still coincide with a real person, so they must not be used for any purpose beyond the test data.
- Canary: `Qorvelle Testcanary` appears only in `COMP-0000001`, in the EML From header and the sign-off. It is recorded in the manifest's `sensitive_test_canaries`. Masking tests must show it never reaches silver, the search index, prompts, responses, logs or errors.

## Consequences you need to know

1. **Split bindings.** The frozen splits are bound to the bronze manifest of the seed they were made from. `split_v2` is bound to `seed-small-evidence-v3-5000`. This revision has its own manifest, so `split_v2` does not verify against it. The transaction assignments are unchanged, but the frozen file's fingerprint check would fail. Do not edit the frozen split to make it pass. A new split file bound to v4 would need its own pre-registration.
2. **Do not build the pipeline from v4 yet.** Complaint names are read into silver, the search index and drafting prompts. Until W1's masking gate covers names, a build from this seed puts clear names into those sinks. Generate the revision now; build, index and draft from it only after masking is in place and its leakage tests pass.
3. **Manifest.** The manifest records the pool sizes, the selection rule and the canary. `verify_manifest` passes on the revision.

## How to regenerate

```powershell
cd d:\capstone\data-pipeline
..\.venv\Scripts\python.exe scripts\create_seed_evidence_v4.py
```

The script refuses to overwrite an existing revision. To regenerate, move or delete the output folder first; the base seed is never changed.

## Tests

`data-pipeline/tests/test_seed_names_v4.py`:

- every complaint has a greeting and sign-off with its name;
- EML `From` headers carry the name;
- the canary appears only in `COMP-0000001`;
- the canary is recorded in the manifest;
- the six transaction, dispute and device files and the evidence folder are byte-identical to the base;
- the manifest verifies;
- the complaint reader parses all 100 complaints with their names;
- the generator refuses to overwrite;
- the generator is deterministic.

## Status

Generated and checked. The next step is W1 Phase 2 (the masking gate for names). Until that is approved and built, this revision is data only.
