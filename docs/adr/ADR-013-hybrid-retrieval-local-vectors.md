# ADR-013: Hybrid retrieval with a local vector index, and no keyword fallback

**Status:** Accepted (2026-12-16). Built and tested on the seed. The retrieval quality of the vector side is not measured (see Results).

## Context

ADR-009 deferred hybrid search. The brief requires hybrid search over cases, disputes and policies with metadata filters. Two later requirements shape the choice: the brief's vector-database failure case (fall back to keyword, re-index on recovery), and the owner's instruction on 2026-12-16 that there should be no fallback.

## Options considered

1. **ChromaDB with a learned embedding model.** The dependency is already in `requirements.txt`. An embedding API would send masked text to an external service, which needs approval, and a local model needs a download.
2. **Local feature-hashed vectors (word and character trigrams, crc32 into 2^18 dimensions, L2-normalised), stored in SQLite.** No model, no network, deterministic. It catches spelling and morphology variants, not synonyms.
3. **Keyword only.** Already built (ADR-009).

## Decision

Option 2. `search/vectors.py` builds one vector per chunk during the index rebuild, in the same transaction as the FTS rows, so the two indexes cannot disagree. `search/hybrid.py` runs keyword BM25 and vector cosine over the same authorised, filtered candidate set. Ranks are fused with reciprocal rank fusion (k=60, pool 50). Vector hits need cosine at least 0.2. Each result is marked `keyword`, `vector` or `both`.

**No fallback.** If the vector table is missing or unreadable, `VectorUnavailable` is raised. The gateway does not return keyword results in its place. The owner chose this, which means the brief's vector-database failure row is not met. Recovery is by re-indexing (`python -m data_pipeline index`), which the tests exercise.

## Measured on the seed

- The cosine cutoff of 0.2 was set from the similarity distribution of the seed. Unrelated queries reached 0.13 to 0.18. Genuine matches reached about 0.25. This was measured once, on the seed.
- At 0.2, none of the seed queries tried reached the vector side without a keyword match. The vector path is exercised by a synthetic chunk in `tests/test_hybrid_search.py`.
- The keyword side uses OR across quoted terms, so filler words match almost everything. The chat path removes stopwords before calling search.

## Trade-offs

- Character-trigram vectors do not understand meaning. Synonyms ("refund" versus "reimbursement") are not matched. A learned embedding would be the next step, after the masking gate is extended to embedding inputs.
- Query-time scoring is a linear scan of the authorised candidates. That is acceptable at 112 chunks. At the brief's scale it becomes the first bottleneck. This is an untested claim until measured.
- Scope and visibility are applied in the same SQL for both rankings. The tests show a restricted chunk and another merchant's chunk stay hidden on the vector path.

## Evidence

`tests/test_hybrid_search.py`: 9 tests (embedding determinism, vector-only hit, restricted chunk hidden on the vector path, merchant scope on the vector path, other merchant's chunk hidden, no-terms query, repeatable fusion, missing index raises and re-index recovers, gateway reports hybrid mode).
