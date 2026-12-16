# ADR-009: Keyword retrieval with SQLite FTS5 (no vector store yet)

**Status:** Accepted (2026-12-16). Built and evaluated on the seed. Results below are limited by the seed data and are not production claims.

## Context

The brief requires hybrid search over past cases, disputes and policies with metadata filters, and a dispute copilot that assembles evidence and states when evidence is missing (FR-11, FR-13). The copilot must not send clear sensitive text to an LLM, an embedding store or a log (brief, Data Protection). The seed's free text is already masked in silver. Three kinds of text exist: 52 merchant evidence documents, 5 risk policies, and 50 complaints. Disputes have no free text.

## Options considered

1. **FTS5 keyword search in the silver SQLite database.** No new service or package. Deterministic, testable, and a fallback that needs no external service.
2. **Vector search only (ChromaDB, with a local embedding model).** Needs an embedding source. An OpenAI embedding would send masked text to an external service, which needs approval. Adds a second store to keep consistent with silver.
3. **Hybrid (FTS5 plus vector).** What the brief names. Deferred: the vector path needs its own masking evidence, failure simulation and index rebuild, and the keyword path has to exist first.
4. **External search service.** Out of scope for a local prototype.

## Decision

Build option 1 now, in the silver database: `search_docs` (metadata per chunk) and `search_fts` (FTS5 over the chunk text, same rowid). Queries are sanitised to quoted alphanumeric tokens, ranked with BM25, filtered in SQL, and limited by the caller's scope in the same statement. A search with no match returns `no_evidence`, which callers must treat as insufficient evidence.

Option 3 (hybrid) remains the target. It is recorded as **not built**, and the brief's vector-database failure case is not yet demonstrated.

**Update (2026-12-16):** hybrid retrieval is now built with a local vector index and no keyword fallback. See [ADR-013](./ADR-013-hybrid-retrieval-local-vectors.md). The text above describes the decision at the time it was made.

## Design points that were decided

- **Masking gate first.** `silver/masking.py` now also masks phone numbers, UPI handles, IFSC codes, account numbers after an account label, and IPv4 addresses. Indexing re-masks text and refuses any chunk that still contains a sensitive kind. The 107 stored texts are unchanged by the new patterns (0 changed), and none has a leak finding.
- **Full rebuild in one transaction, not per source.** The corpus is small, and a full rebuild is the simplest way to keep the index and the source in step. The rebuild is idempotent: the same source gives the same `index_version`.
- **Authorization in SQL.** Analysts and support agents see general chunks. Merchant users see only their merchant and are refused another merchant's ID. Restricted chunks need the investigator role and the `restricted_notes` entitlement. Denials are logged with the role and reason only.
- **No restricted source in the seed.** The restricted path is tested with a fixture row in a temporary copy. The seed has no investigation notes.

## Results (seed, 2026-12-16)

Index: 112 chunks from 107 sources (5 policies split into 10 chunks). Tests: 216 OK across the pipeline suite.

Golden set: one query per dispute, built from a fixed phrase per reason code, with the dispute's merchant and reason as filters. Expected results are the merchant evidence chunks carrying that `dispute_id`. Recall at 5:

| Measure | Result |
|---|---|
| Mean recall at 5, with merchant and reason filters | 50.0% (25 of 50 disputes with full recall) |
| Control: same phrase, no filters | 0.0% |
| Mean search completeness (required types found in the top 5) | 8.0% |
| Linked evidence complete (structural, from `dispute_evidence`) | 1 of 50 |
| Latency, 50 queries, p50 / p95 | 0.69 ms / 0.87 ms |

Per reason: goods_not_received 100% (8 disputes), fraudulent_transaction 100% (17), service_not_provided 0% (12), duplicate_processing 0% (13).

## What the results mean

- **The filters do most of the work.** Without filters, the search finds none of the expected chunks. With merchant and reason filters, each query has only one or two candidates, so any matching term returns them. The 100% figures for two reasons come from that, and they are not evidence that ranking works.
- **Two reasons have no matching words.** The merchant evidence template says "Order status: fulfilled, Delivery status: confirmed" for every reason code. Phrases for service and duplicate processing share no words with it, so the search cannot find those documents.
- **The evidence text does not support every claim.** The same template is used for all reasons, so it cannot support a service-not-provided or duplicate-processing representment. This is a data limit.
- **Complaints cover few disputes.** Complaints link to transactions 1 to 50, and only one dispute's transaction has a complaint. The proposed required-evidence table asks for a complaint for most reasons, so 49 of 50 disputes are reported as insufficient. That is the correct outcome under FR-13, and it is a coverage gap in the data.

These results describe this seed. They are not a measure of retrieval quality on real evidence.

The immutable baseline remains unchanged. A separate evidence-v2 revision was later added as a lexical positive-control fixture; its results and limits are recorded in [seed_evidence_v2.md](../seed_evidence_v2.md). Do not combine the two result sets.

## Required evidence table: proposal only

`REQUIRED_EVIDENCE` in `search/evidence.py` is a proposal for the project owner to review. It is not generated by any model. Changing it changes the insufficient-evidence outcome, so it needs owner sign-off before it is used for any real decision.

## Trade-offs

- **Benefit:** no external service, deterministic results, citations with offsets, and a fallback that needs no vector store.
- **Cost:** keyword matching misses synonyms. The seed shows this directly: a reason phrase that shares no words with the evidence finds nothing.
- **Limit:** the masking gate covers the patterns listed above, not every sensitive value. Names and free-form addresses are not masked, which is a known gap.
- **Limit:** the authorization model is a stub. The caller supplies the principal, and nothing authenticates it.

**Revisit if:** the vector path is built (option 3), if the evidence corpus gains real synonyms or longer documents, or if the required-evidence table changes after owner review. Each change needs a re-run of `eval-retrieval`, with the control reported next to the filtered result.
