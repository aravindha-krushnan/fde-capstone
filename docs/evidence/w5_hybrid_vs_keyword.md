# W5 evidence: hybrid search against keyword-only on the golden set

Date: 2026-12-16. Branch `requirement1-basic`. Script: `data-pipeline/scripts/compare_hybrid_retrieval.py`
(read-only). Golden set: `search/evaluate.py`, 50 disputes, k = 5, same queries, filters and expected
evidence for both arms.

## Result (live database, rebuilt in extract mode with LlamaParse OCR)

| Arm | Mean recall@5 | Disputes with full recall | Mean search completeness | p50 ms | p95 ms |
|---|---|---|---|---|---|
| Keyword only | 50.0% | 25 / 50 | 8.0% | 0.7 | 1.3 |
| Hybrid | 50.0% | 25 / 50 | 8.0% | 0.7 | 1.1 |

Unfiltered control (keyword, no filters): mean recall 0.0%.

The same 25 disputes are missed by both arms. Hybrid did not change any dispute's result on this set.

The same comparison on the pre-rebuild database (`copilot.before-extract.sqlite3`, records mode) gives the
same recall and the same 25 of 50 full-recall disputes. The rebuild did not change retrieval recall.

## What this does and does not show

- **Hybrid does not beat keyword-only on this golden set.** The plan says this result is reported as it is.
- The golden set is built from fixed phrases per reason code. Its expected evidence is keyword-friendly, so it
  cannot show a benefit from semantic matching. A different query set would be needed to test that.
- The 50% recall is a property of the golden set and the current evidence, not a claim of retrieval quality.
  The earlier evidence-v2 revision reports 100% filtered recall. That is a different database and a different
  revision, so the two numbers are not comparable.
- Latency is measured on 50 queries over 112 indexed chunks. It is not evidence of scale. The vector side is a
  linear scan at query time, so it will not scale to a large index without changes.

## Release note (required by the plan)

- The vector index is a **stand-in**: hashed word and character trigrams (`search/vectors.py`). It is not an
  embedding model. The brief's semantic search requirement is only partly met.
- Fallback: if the vector index cannot be read, `hybrid_search` returns keyword-only results with
  `degraded: true`. Tested by dropping the vector table in a temporary copy (`tests/test_hybrid_search.py`).
- Filters (merchant, reason code, payment method, date) and the authorisation scope apply to both arms. Tested
  in `tests/test_hybrid_search.py`.
- The test split was not read.
