# Versioned dispute evidence revision

`seed-small-evidence-v2` is an opt-in evidence revision for retrieval and drafting checks. The original `seed-small` remains unchanged and is still the baseline for the existing project results.

## What changed

- The transaction CSV and JSONL files are byte-identical to the original seed. Transaction IDs, labels, and the frozen fraud split are unchanged.
- The generic merchant evidence templates are replaced with 50 reason-specific synthetic text records, one for each dispute. The records cover goods not received, service not provided, fraudulent transaction, and duplicate processing.
- One synthetic customer complaint is added for every dispute. Existing complaints are retained, bringing the total from 50 to 100.
- CSV and XML dispute evidence references point to the revision's merchant record and complaint. Each raw source file is covered by the revision's own SHA-256 manifest.
- `search_docs` now associates a complaint with the first dispute for its transaction, so a reason-code filter can include that complaint. If multiple disputes share one transaction, the association is deterministic by dispute ID.

The new evidence is deliberately synthetic. It contains no real customer details or payment credentials. A PAN-shaped test canary is present in one source record and is masked before storage and indexing.

## Evaluation

Built from the versioned seed and measured on 2026-12-16:

| Measure | Result |
|---|---:|
| Disputes | 50 |
| Linked complete under the current proposed `REQUIRED_EVIDENCE` table | 50 / 50 |
| Filtered recall at 5 | 100% (50 / 50 disputes) |
| Filtered search completeness | 100% |
| Unfiltered control recall at 5 | 0% |

The evaluator's reason phrases are intentionally present in the synthetic evidence, so these numbers are a lexical positive control. They show that links, filters, citations, and abstention checks work on a fully populated fixture; they do not establish production retrieval quality or prove the brief's 90% target on representative evidence.

The drafting flow was exercised for one dispute of each reason type with a fake model that quotes the supplied excerpts. All four returned cited drafts. No live LLM request was made with this revision, so live model relevance and the brief's two-letter target remain unverified. `REQUIRED_EVIDENCE` is still a proposal pending owner review.

## Recreate and use

Run from `D:\capstone\data-pipeline`. The generator refuses to overwrite an existing revision; review or archive the current revision before intentionally producing another one.

```powershell
python scripts\create_seed_evidence_v2.py
python -m data_pipeline build --seed-dir ..\seed_data\seed-small-evidence-v2 --db ..\database\copilot-evidence-v2.sqlite3 --no-sync
python -m data_pipeline index --db ..\database\copilot-evidence-v2.sqlite3
python -m data_pipeline eval-retrieval --db ..\database\copilot-evidence-v2.sqlite3
```

The separate database keeps the original seed's evaluated results intact. The `build` command's `--no-sync` option prevents live events from entering the evaluation dataset.
