# ADR-001: Store fraud scores in a separate table

**Status:** Accepted (selected by the project owner, 2026-12-15)

## Context

Scoring produces a score, rule version, model version, reason codes, and timestamp for every transaction. The silver `transactions` table already has `fraud_score` and `reason_codes` columns, which are empty.

## Options considered

1. Fill the existing `fraud_score` and `reason_codes` columns.
2. Create a new `scores` table with one row per transaction per scoring run.

## Decision

Create a new `scores` table.

## Trade-offs

- **Benefits:** Rescoring with a new model version does not overwrite the previous result, so runs can be compared and audited. Scores can be traced to exact rule and model versions (EV-08). The seed's `transactions` table remains a faithful copy of source records.
- **Costs:** Reading the latest score requires an extra join, and the database has one more table to migrate.

**Revisit if:** The system only needs to retain the latest score and never compare scoring runs; then storing scores on `transactions` may be simpler.
