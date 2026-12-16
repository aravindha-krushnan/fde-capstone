Written for: the project owner and reviewers, as evidence for the remaining basic-requirement items (2026-12-16).

# Remaining basic requirements: evidence

## 1. Ingestion of each source type (reconciled)

`tests/test_ingest_reconciliation.py` compares database row counts with the seed's own files.

| Source | Files | Database rows |
|---|---|---|
| Transactions | 500 CSV rows + 500 JSON lines | 1,000 |
| Disputes | 25 CSV rows + 25 XML records | 50 |
| Complaints | 50 EML/TXT files | 50 |
| Device events | 1,000 JSON lines | 1,000 |
| Documents | 52 evidence files + 5 policies | 57 |

Evidence and policy text comes from `document_records.jsonl`, which the seed provides already extracted. **Build-time OCR is not exercised.** Image and PDF extraction goes through `silver/llamaparse.py` (a cloud parser, LlamaParse) only on demand. No OCR run is evidenced here.

## 2. Real-time scoring

`data_pipeline/scoring/stream.py` scores live transactions that have no score yet (`python -m data_pipeline score-pending`).

- **Same features as batch.** Both paths call `features.feature_values`. `tests/test_stream_scoring.py` checks streaming features and scores against the batch results for every stored transaction (features) and for 300 transactions (scores and reason codes).
- **Late events.** An event dated before all stored transactions gets the features batch would give it.
- **Idempotent catch-up.** Replaying a scored backlog writes nothing new (scores primary key and `INSERT OR IGNORE`).
- **Refuses active rules.** `rules_v2` has none. The streaming scorer raises if one is ever active.

Latency, single process on this machine, SQLite, 500 synthetic live events, one row committed per event:

| Measure | Result |
|---|---|
| Median per event | 30.5 ms |
| P99 per event | 89.7 ms |
| Catch-up of 500 events | 18.2 s |

This is one measurement on a 1,000-transaction database. It is not a throughput claim, and it does not show the brief's 10,000 TPS or the 100 ms P99 at scale. History queries grow with the customer, card and device history, and the commit per event is a cost. Both are untested at scale.

## 3. Analyst console in a browser

Checked in headless Chrome 158 against the running API (`python -m data_pipeline.api serve`), with a real analyst session on a copy of the seed database.

| Check | Result |
|---|---|
| Session accepted, role shown | analyst.ravi (analyst) |
| Case queue | 14 cases |
| Dispute queue | 40 open disputes |
| Case graph (click a case) | 27 transactions, 1 shared entity, 28 drawn elements |
| Chat, deadline question | Answered: 27 disputes overdue or due within 48 hours |
| Dispute workbench, evidence | Returned the dispute's cited evidence |
| JavaScript exceptions or console errors | None |

The approval queue showed its empty-state row (no proposed actions in that copy).

## 4. Customer names: not masked

Still open. Presidio's name detection needs the spaCy English model, which could not be downloaded here (GitHub timed out, and the model is not on the PyPI index). Until it is, names in complaints and emails are not masked by the gate.

## Tests

372 tests pass across the pipeline suite. New in this step: 5 streaming-scoring tests, 5 ingestion reconciliation tests, 12 subnet tokenisation tests.
