# Plan: retrieval layer with SQLite FTS5

Written for: the project owner and the reviewers, to show how keyword retrieval over masked text will be built and checked. Tasks are tracked in [todo.md](./todo.md). Architecture context is in [architecture.md](./architecture.md) (Data layers and Dispute evidence sections).

Scope: retrieval only. It finds masked records and returns them with citations and metadata filters. It does not generate answers, and it does not call an LLM. Drafting, the copilot chat, and any LLM step come later and build on this layer.

Status (2026-12-16): Phases 0 to 9 are built and tested (216 tests OK) on the immutable baseline seed. Baseline golden-set recall is 50% with filters and 0% without them; structural evidence completeness is 1 of 50. The opt-in [evidence-v2 revision](./seed_evidence_v2.md) exercises all 50 linked evidence sets and reaches 100% on the filtered lexical fixture. Its evidence phrases are deliberately seeded, so the result is not a production-quality claim. `REQUIRED_EVIDENCE` remains a proposal pending owner review. Baseline results, the control, and limits are in [ADR-009](./adr/ADR-009-keyword-retrieval-with-fts5.md).

Requirements covered: Basic "Hybrid search over past cases, disputes and policies with metadata filters (merchant, reason code, payment method, date)"; the citation part of "Dispute copilot"; FR-11 (assemble evidence) and FR-13 (state insufficient evidence); access control negative tests (retrieval of restricted notes through search results).

Hybrid note: this plan is keyword search only (FTS5 with BM25 ranking). The brief's "hybrid" means keyword plus vector search. Vector search (ChromaDB, per the architecture doc) is a later phase, and it is not built here. The FTS5 index is also the fallback the brief requires when the vector store is unavailable.

## What the baseline data shows (checked 2026-12-16)

- SQLite in Python has FTS5 (SQLite 3.50.4).
- Text that can be indexed, all already masked at silver:
  - `documents.extracted_text_masked`: 52 `merchant_evidence` documents and 5 `risk_policy` documents, all non-empty.
  - `complaints.body_masked`: 50 complaints, all non-empty.
- `disputes` has no free text: 50 rows, filterable by `reason_code`, `status`, `due_at`, and linked `txn_id`.
- `documents` links to `txn_id` and `dispute_id` for evidence. This gives labelled pairs for evaluation (see Phase 7).
- No case text exists yet. Case search is added when cases carry notes.

## Prerequisite: masking must cover the brief's data classes

The index is only as safe as the text it receives. `silver/masking.py` masks card-number-shaped values and emails only. Before any text is indexed, it must also mask phone numbers, UPI IDs, bank account numbers and IFSC codes, and IP addresses (with subnet-aware tokens), and it needs direct unit tests. Indexing refuses any text that still contains a card-number-shaped value or an email. This is a hard gate, not a warning. Gap analysis and the masking work are tracked in the todo, under the masking prerequisite.

## Design

### Tables

- `search_docs` (regular table, one row per indexed chunk): `doc_id` (primary key, e.g. `DOC-EVID-000002-003`), `source_type` (`merchant_evidence`, `risk_policy`, `complaint`), `source_id` (e.g. `EVID-000002`), `chunk_no`, `txn_id`, `dispute_id`, `merchant_id`, `reason_code`, `payment_method`, `event_date`, `visibility` (`general` or `restricted`), `index_version`, `indexed_at`.
- `search_fts` (FTS5 virtual table): `text` column only, with `rowid` equal to `search_docs.rowid`. Keeping the text in one column keeps the ranking simple.

Metadata filters run in SQL on `search_docs`. Text matching runs on `search_fts`. A query joins the two.

### Indexing

1. Read masked text from `documents` and `complaints` through a read-only connection.
2. Chunk each document by paragraph, up to a fixed size (about 800 characters), with `chunk_no` and character offsets kept for citation.
3. Validate each chunk with a pydantic model (`SearchDocIn`) that refuses card-number-shaped values, emails, and unknown source types. A batch with one invalid row writes nothing.
4. Rebuild per source in one transaction (delete rows for that source, insert the new ones). The rebuild is deterministic, so a second run gives the same rows.
5. Record `index_version` (a hash of the chunker settings and the source row counts) in `metadata`, for reproducibility (EV-08).

### Querying

1. Sanitise the user query. Each token is quoted, so FTS5 operators (`AND`, `NOT`, `*`, `:`, `"`) in user input have no effect. Empty queries return nothing.
2. Apply filters in SQL: `merchant_id`, `reason_code`, `payment_method`, `date_from`, `date_to`, `source_type`.
3. Rank with BM25. Return the top k (default 5) with `source_id`, `chunk_no`, a masked snippet (`snippet()`), the score, and the matched filters, so every result is a citation.
4. If no result passes the threshold, return an explicit "no evidence found" result. Callers must treat it as insufficient evidence, not as an empty success.

### Authorization (enforced in the query, not in the UI)

- A principal carries a role and a merchant scope. A merchant user sees only chunks whose `merchant_id` is their own. Changing an ID in the request must not widen the scope (IDOR test).
- Chunks with `visibility = 'restricted'` (for example, fraud investigation notes) are returned only to roles that hold the entitlement. The check is in the SQL `WHERE` clause, so similar-case lists, summaries and citations cannot leak them.
- Authorization is checked on every query. No result is cached across a role change.

### Fallback and failure

- FTS5 is local and has no external service, so the brief's vector-database failure case is handled by design: the vector path (later) falls back to this index.
- If the index is missing or its `index_version` does not match the source data, search refuses with a clear status. It does not return stale results silently.

## Phases

### Phase 0: Setup and checks
- Confirm FTS5 works in the project venv (done: SQLite 3.50.4).
- Confirm the counts above (52 evidence, 5 policies, 50 complaints, 50 disputes). Stop if they differ.
- Decide the index location: the same silver database, as the architecture doc plans (decision to confirm).

### Phase 1: Masking gate
- Extend `mask_text` to phones, UPI IDs, bank accounts and IFSC codes, and IP addresses (subnet token). Unit tests for each pattern, plus negative tests (no false masking of ordinary text such as amounts or dates).
- Canary test: seed known sensitive values into source text and assert none survive into silver.

### Phase 2: Schema and index build
- `search_docs` and `search_fts` tables; `index_version` in metadata.
- `correlation`-style pure functions: chunker, `SearchDocIn` model, storage writer (all-or-nothing, idempotent rebuild).
- Tests: chunks keep offsets; a rebuild gives the same rows; an invalid chunk writes nothing; a card-shaped value is refused and not echoed.

### Phase 3: Query and filters
- Query sanitiser and search function with the filters above, BM25 ranking, `snippet()` excerpts, and the no-evidence result.
- Tests: FTS operators in user input are inert; each filter narrows results correctly; an empty query returns nothing; a term that does not occur returns "no evidence".

### Phase 4: Authorization
- Principal model (role, merchant scope, entitlements), enforced in SQL.
- Negative tests, each must fail safely and be logged: a merchant reading another merchant's chunk by changing `merchant_id`; a non-entitled role reading a restricted chunk through search, summary or citation; a revoked role after a previous allowed query.

### Phase 5: Commands
- `python -m data_pipeline index`: rebuilds the index from silver (verifies masking gate first).
- `python -m data_pipeline search "<query>" [--merchant ID] [--reason CODE] [--payment-method M] [--from DATE] [--to DATE] [--role ROLE]`.
- Tests on a copy of the database; output matches function results.

### Phase 6: Dispute evidence retrieval (FR-11)
- For a dispute, build the evidence set from the index: documents linked by `dispute_id`, plus the disputed transaction's merchant and reason code as filters. Each item carries its citation.
- Output lists which evidence types are present and which are missing for the reason code. A missing type is reported as insufficient evidence (FR-13). The list of required evidence per reason code is a small, explicit table, reviewed by you, not generated.

### Phase 7: Evaluation (EV-03, EV-08)
- Golden set from the seed: for each dispute, the query is built from its reason code and disputed merchant (not from labels). Expected results are documents with that `dispute_id`.
- Measure recall at 5, and evidence completeness (share of required evidence types found), with counts.
- Measure latency at p50 and p95 on the seed (target: under 8 seconds at p95 for a copilot answer, the retrieval part should be a small fraction of that).
- Report results honestly, including misses. Targets from the brief: dispute evidence completeness of at least 90% on the labelled set.

### Phase 8: Tests
- Masking gate and canary (Phase 1).
- Injection: FTS operators and quoting in user input.
- Filters and ranking.
- Authorization negative tests (Phase 4), with logged denials.
- Idempotent rebuild; stale-index refusal.
- Full pipeline suite from `data-pipeline/` with the 60-second timeout.

### Phase 9: Documentation
- `docs/architecture.md`: retrieval moves from "not started" to "built" after tests pass; note that the vector path is not built.
- `README.md`: index and search commands; the no-LLM statement.
- ADR-009: FTS5 keyword retrieval, options considered (FTS5, ChromaDB only, external search service), decision and trade-offs.

## Decisions to confirm

1. **Index location:** the same silver database (recommended, as the architecture plans) or a separate index file.
2. **Scope of first build:** complaints, merchant evidence and risk policies (recommended). Cases are added when they carry text.
3. **Authorization model:** the prototype uses a principal passed in by the caller, with roles and merchant scope, and no login. This must be stated in the release notes as a stub.
4. **Vector search:** deferred, not built. The brief's hybrid requirement is met for now by keyword search, and this must be stated as partial.

## Known limits

- Keyword search misses synonyms (for example "not delivered" versus "goods not received" unless both words occur). The golden set will show how often this costs recall.
- The corpus is small (about 107 documents and 50 complaints), so the ranking results describe this data, not production volume.
- Snippets and citations are only as good as the masking. The masking gate in Phase 1 comes first for that reason.
