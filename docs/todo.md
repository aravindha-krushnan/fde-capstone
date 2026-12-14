# TODO: Dispute work queue (read-only vertical slice)

> Completed task log. File paths below are as they were when the work was done; see the README's repository layout for current locations (the queue now lives in `data-pipeline/data_pipeline/gold/`, validation models in `silver/models.py` and `gold/models.py`).

Goal: show open disputes from the existing SQLite schema, ordered by source due date, with a configurable demo priority flag for items due within 48 hours. Masked data only. Read-only.

## Findings from inspection

- DB: `data/generated/seed-small/copilot.sqlite3`. Table `disputes` has 50 rows: 40 `open`, 10 `responded`. `due_at` is ISO-8601 UTC with `Z`.
- Metadata `as_of` = `2026-12-14T12:00:00Z`. Use it as the default "now" so output is reproducible.
- Disputes table has no free text and no card data. The sensitive fields live in `transactions` (`card_token`, `bin`, `last4`, `ip`, ...). The queue must not select them.
- Stack: Python 3.13, stdlib only (`sqlite3`, `argparse`, `unittest`). Tests run from `D:\capstone` with `python -m unittest discover -s tests -v`. No new dependencies.
- Pattern to follow: `data/generator_app/` package with `__main__.py` and argparse CLI; `storage.initialize_database` / `insert_*` helpers for test fixtures.

## Plan

1. [x] Create package `copilot_app/` with `__init__.py`.
2. [x] `copilot_app/dispute_queue.py`:
   - Open the DB read-only (`file:...?mode=ro`, `uri=True`).
   - Allowlisted SELECT: `dispute_id`, `txn_id`, `reason_code`, `received_at`, `due_at`, `status`, evidence count (from `evidence_refs`).
   - Filter `status = 'open'`, order by `due_at ASC, dispute_id ASC`.
   - Compute `hours_until_due` relative to `as_of` (argument, else metadata `as_of`, else now).
   - `demo_priority` = `hours_until_due <= window_hours` (default 48, configurable). Overdue items are flagged as overdue. Label it as a demo setting, not a card-network rule.
   - Return plain dicts; no card, IP, device, or customer fields.
3. [x] `copilot_app/__main__.py` and `copilot_app/cli.py`: `python -m copilot_app queue [--db PATH] [--as-of ISO] [--window-hours N] [--json] [--limit N]`.
4. [x] `tests/test_dispute_queue.py` (stdlib unittest, temp DB built with `initialize_database`):
   - Only open disputes returned; ordering by due date, tie-break by id.
   - 48h window boundary: inside, exactly at, outside; configurable window changes flags.
   - Overdue items flagged and not hidden.
   - Read-only: write attempt through the queue connection fails; no rows change.
   - Masking: canary card token / IP / customer id in `transactions` never appears in queue output (dict keys or JSON text).
   - Seed DB smoke test: 40 rows from the starter seed, sorted, and `as_of` default from metadata.
   - CLI smoke test: `--json` output parses and matches the function output.
5. [x] Run `python -m unittest discover -s tests -v` (all tests, including the existing generator tests) and the CLI against the seed DB.
6. [x] Docs:
   - `README.md`: project status (queue implemented, read-only, no analyst console yet), run command, test command.
   - `docs/architecture.md`: one short note under Prototype architecture on the queue and the demo-only 48h flag.
   - `docs/requirements.md` left unchanged: FR-14 is only partly covered (no deadline service, no console).
7. [x] Final report: what is implemented, what is verified, what remains (analyst console, approval queue, evidence search, drafting, scoring).

## Out of scope (explicit)

- No real payment integrations, no network submission, no autonomous actions.
- No invented company policies or card-network deadline rules.
- No writes to SQLite from the queue; no changes to the generator or archived data.
- No commit unless asked.

## Pydantic validation (added)

- [x] `requirements.txt`: `pydantic>=2.7,<3.0` (tested with 2.14.3).
- [x] `data/generator_app/models.py`: `TransactionIn`, `DisputeIn`. Used by `storage.insert_transaction` and `storage.insert_dispute`. Replaces the hand-written `validate_transaction`.
- [x] `copilot_app/models.py`: `QueueRequest`, `QueueSourceRow`, `QueueItem`. Used by `build_queue`.
- [x] `tests/test_validation_models.py`: accept/reject rules, no-echo of PAN values, fail-closed writes, and all 1,000 transactions and 50 disputes in the starter seed.
- [x] Verified: full test run 32/32 OK; rebuilding the starter seed DB produces a SQL dump byte-identical to the pre-change baseline.

## Review

- Tests: `python -m unittest discover -s tests -v` → 13 tests, OK (11 new queue tests, 2 existing generator tests). Installed `requirements.txt` (Pillow) first; the generator test import failed without it.
- CLI: `python -m copilot_app queue --limit 12` against the starter seed → exit 0, 40 open disputes total: 14 overdue (due 2026-12-14T08:00Z), 13 inside the 48h window (due 2026-12-15T12:00Z), 13 later (due 2026-12-19T12:00Z).
- Not committed. New files: `copilot_app/`, `tests/test_dispute_queue.py`, `docs/todo.md`. Modified: `README.md`, `docs/architecture.md`.
