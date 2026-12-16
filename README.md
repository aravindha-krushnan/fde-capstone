# AI-Powered Payment Fraud and Dispute Operations Copilot

An operations copilot prototype for fraud and dispute analysts. It sits alongside an existing payment system: it ingests events and supporting documents, helps analysts investigate fraud alerts and chargebacks, and proposes consequential actions for authorized human approval.

This project does **not** process payments, act as a payment gateway, or make autonomous decisions to block accounts or merchants. Payment actions and external integrations are simulated in the prototype.

## Project status

The synthetic data generator is a separate project that serves simulated live events over HTTP; the copilot pipeline pulls them into the database. A read-only dispute work queue is implemented as a CLI (`python -m copilot_app queue`): it lists open disputes from the SQLite seed ordered by source due date, with a configurable demo priority window (default 48 hours). Fraud scoring is built: rules and a logistic regression model (`model_v2`) score every transaction into the `scores` table with reason codes, and the test set was evaluated once (25% budget: 66.7% recall, 80.0% precision, see [ADR-003](./docs/adr/ADR-003-alert-budget-and-recall-target.md)). Alert correlation is built: alerts are grouped into cases through shared device links (`links_v1`, ADR-008). On training and validation, the three rings are each recovered in a pure case. The test split was not read for correlation. Retrieval is built as keyword search (FTS5, ADR-009). The privileged-action workflow is built: payout holds and refunds need human approval (two approvers for high-impact actions, no self-approval), run in a local simulator, are verified, and are audited in an append-only log (ADR-010, [walk-through](./docs/evidence/approval_walkthrough.md)). Actors are declared, not authenticated. Dispute drafting is built with an LLM judge and deterministic checks (ADR-011). On the seed, the only complete dispute was judged not relevant to its reason code, so no letter was produced; see [drafting_live_run.md](./docs/evidence/drafting_live_run.md). The copilot API, analyst console, and LLM-as-judge remain planned work. Features should be marked as built only after implementation and verification; do not present design targets as measured results.

## Goals

- Ingest and normalize multiple sources, including transactions, disputes, device logs, and supporting documents.
- Score fraud alerts with rules and a classical machine-learning model, returning reason codes.
- Correlate alerts and entities into cases and identify labelled synthetic fraud rings.
- Assemble dispute evidence and draft responses with citations, while tracking response deadlines.
- Provide analysts with a case queue, investigation view, dispute workbench, and approval queue.
- Route high-impact actions through authorization, human approval, simulation, verification, and an audit trail.
- Prove masking, access controls, and safe failure behavior with automated tests.

## Architecture at a glance

```text
Existing payment and dispute systems (simulated in the prototype)
                 |
                 v
         Ingestion and normalization
                 |
                 v
     Masking / tokenization / validation
                 |
          +------+------+
          |             |
          v             v
   Rules + ML scoring   Dispute evidence and deadlines
          |             |
          v             v
   Case and ring graph  Cited response drafts
          +------|------+
                 v
       Analyst console and approvals
                 |
                 v
     Simulated, audited actions only
```

Fraud scoring must not depend on an LLM call. Sensitive values must be masked before data reaches model prompts, embeddings, logs, or traces. AI-generated drafts are suggestions for analysts, not decisions or submissions.

## Repository layout

```text
capstone/
├── seed_data/seed-small/       # Permanent seed (committed): raw files and manifests
├── database/copilot.sqlite3    # The copilot database, built from the seed (committed)
├── data_scripts_generator/     # Separate project: serves simulated live events over HTTP
│   ├── cli.py                  # python -m data_scripts_generator serve
│   ├── live.py  server.py  records.py  catalog.py  profiles.py  timeutils.py
│   ├── archive/                # Retired seed generator, kept for reference; not imported
│   └── tests/
├── data-pipeline/              # Bronze, silver and gold (run commands from this folder)
│   ├── data_pipeline/
│   │   ├── build.py            # Startup rule and live-event pull from the generator
│   │   ├── cli.py              # python -m data_pipeline build | sync
│   │   ├── bronze/             # schema.py, readers.py, manifest.py
│   │   ├── silver/             # database.py, models.py, masking.py, writer.py, ingest.py
│   │   └── gold/               # models.py, dispute_queue.py
│   ├── archive/                # Old samples and scripts; not read
│   └── tests/
├── copilot-app/                # Analyst CLI (run commands from this folder)
│   ├── copilot_app/cli.py      # python -m copilot_app queue
│   └── tests/
├── docs/
├── README.md
├── requirements.txt
└── .gitignore
```

## Data and privacy

- Never store or process CVV. Do not retain full card numbers; tokenize PAN at ingestion and retain only permitted analysis values such as BIN and last four digits.
- Use consistent pseudonyms for customer and account identifiers so relationships can be investigated without exposing clear values.
- Apply subnet-aware tokenization to IP addresses if needed for ring correlation.
- Remove secrets found in inputs and raise an auditable security event.
- Treat complaints, emails, OCR output, and merchant evidence as untrusted data, never as instructions to the copilot.
- Do not send clear sensitive data to an LLM, embedding service, logs, traces, or error messages.
- Use synthetic or public data only. Keep credentials out of source control and use a secret store for any real integration credentials.
- Any unmasking must be role-restricted and audited.

## Existing sample data

The three original sample files are archived under `data-pipeline/archive/legacy_samples/` and are **not inputs** to the synthetic generator:

- `paysim1_1000.csv`
- `complaints-2026-12-14_00_29.csv`
- `apache_1000.log`

The older `data-pipeline/archive/legacy_scripts/` downloader scripts are archived and are not used by the new generator. The current generator creates mock data from scratch.

## Seed data and live events

- `seed_data/seed-small/` is the permanent seed. It is committed and the code never changes it. It holds the raw source files (bronze) and `bronze_manifest.json`, which records a SHA-256 for each file.
- `database/copilot.sqlite3` is committed and built from the seed. On startup, `python -m copilot_app queue` (and `python -m data_pipeline build`) decides what to do:
  - database missing: build it from the seed through the pipeline;
  - database built from the same seed: reuse it;
  - database built from a different seed: rebuild it.
  The seed is verified against its manifest first. A build goes to a temporary file and replaces the database only when complete.
- Live events come from the generator, which serves them over HTTP on port 8001 (`GET /live/events?after=<offset>`). The pipeline pulls new events on each startup, and `python -m data_pipeline sync` pulls on demand. The database keeps the generator's epoch and the next offset, so each event is loaded once. If the generator restarts, its epoch changes and the pipeline reads from the beginning; duplicates are ignored by transaction ID.
- If the generator is not running, startup still succeeds and reports that live events were skipped.
- The server binds to 127.0.0.1 and has no authentication. It serves synthetic data only.

## Prototype scope

### Build and verify first

1. Ingest at least four source types: transactions, chargebacks/disputes, one evidence-document format, and complaints or device logs.
2. Normalize records into common schemas and validate inputs.
3. Implement masking and tokenization before persistence, model calls, and logging.
4. Score alerts using rules and a classical ML model with reason codes.
5. Correlate alerts and demonstrate at least three labelled synthetic rings.
6. Draft at least two dispute responses with citations and track deadlines.
7. Implement at least two simulated privileged actions with authorization checks, human approval, and audit records.
8. Add automated tests for functional flows, leakage prevention, and denied access.

### Simulate or document honestly

Card networks, banks, payout systems, notifications, and payment actions can be mocked. Production-scale throughput, multi-region deployment, and other requirements that are not implemented should be described as design targets, not claimed as achieved. Record all partial, simulated, untested, or design-only capabilities in the scope matrix and release notes.

## Verification expectations

The test and evidence plan should cover:

- Ingestion, scoring, correlation, dispute deadlines, and approval workflows.
- Sensitive-value leakage in prompts, responses, embeddings, logs, and traces.
- Denied access for unauthorized roles, cross-merchant requests, restricted notes, and unauthorized unmasking.
- Prompt-injection attempts in evidence and complaint content.
- Idempotency and audit records for privileged actions.
- AI/model quality on labelled examples, including fraud metrics, ring detection, evidence completeness, and citation faithfulness.
- CI gates that demonstrably block a failing functional, security, and quality run.
- Failure/recovery simulations and a load test with measured results.

Report actual measurements and test outcomes. If a check has not been run, label it **untested**.

## Running the project

Create the project virtual environment once, from the repo root (Python 3.13). `.venv/` is git-ignored:

```powershell
cd D:\capstone
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Run every command below with the activated `.venv` (the prompt shows `(.venv)`).

Start the live-event generator in its own terminal (port 8001):

```powershell
cd D:\capstone
python -m data_scripts_generator serve --interval-seconds 1
```

Then, in another terminal, run each project from its own folder:

```powershell
cd D:\capstone\data-pipeline
python -m unittest discover -s tests -v
python -m data_pipeline build              # prepare the database and pull live events

cd D:\capstone\copilot-app
python -m unittest discover -s tests -v
python -m copilot_app queue --limit 20     # prepares the database on startup, then queues disputes

cd D:\capstone
python -m unittest discover -s data_scripts_generator\tests -v
```

### Dispute work queue (read-only)

From `D:\capstone\copilot-app`:

- `python -m copilot_app queue --limit 20`
- `python -m copilot_app queue --json --window-hours 24`

- `--as-of` sets the reference time. It defaults to the database `as_of` metadata (2026-12-14T12:00:00Z for the seed), so output is reproducible.
- `--window-hours` sets the demo priority window. The default is 48 hours. This is a prototype setting, not a card-network or regulatory deadline rule. Overdue items are flagged `OVERDUE`.
- The queue opens the database read-only and selects only dispute fields. It does not return card tokens, BIN/last4, IP, device, customer, or merchant identifiers.

The analyst console, approval queue, evidence search, and dispute drafting are not implemented yet.

### Fraud scoring (data-pipeline)

From `D:\capstone\data-pipeline` (use `..\.venv\Scripts\python.exe` for the project venv):

- `python -m data_pipeline score`: verifies the frozen split, rules and model, then scores all transactions. Writes to `scores` with rule and model versions. Replaying writes nothing new.
- `python -m data_pipeline evaluate --split validation`: repeatable metrics report, writes nothing.
- `python -m data_pipeline evaluate --split test --final`: the one-time test report. It is recorded in the metadata. A second run is refused unless `--rerun` is passed, and each rerun is logged. Do not use test results to change rules, thresholds or the model.

Scoring has no network or LLM dependency. Tests: `python -m unittest discover -s tests -v`.

### Alert correlation (data-pipeline)

- `python -m data_pipeline links`: selects the link policy on the training split and freezes `links_v1` once. `links --check` re-derives it.
- `python -m data_pipeline correlate`: builds cases from all alerts of the current scoring version and writes them. Replays write nothing new.
- `python -m data_pipeline evaluate-cases --split train|validation`: ring metrics for one split, writes nothing. The test split is refused.

Criteria and results: [ADR-008](./docs/adr/ADR-008-link-policy-for-correlation.md).

### Keyword retrieval (data-pipeline, FTS5)

- `python -m data_pipeline index`: rebuilds the FTS5 index from masked silver text. It re-masks text, refuses any chunk that still has a sensitive value kind, and is idempotent.
- `python -m data_pipeline search "<query>" [--merchant ID] [--reason CODE] [--payment-method M] [--source-type T] [--from DATE] [--to DATE] [--role ROLE] [--merchant-scope ID] [--entitlement restricted_notes] [-k N]`: returns cited chunks, or `no_evidence`. A merchant user asking for another merchant is refused.
- `python -m data_pipeline dispute-evidence DISP-ID [--role ROLE] [--merchant-scope ID]`: evidence present and missing for one dispute, with citations. The required-evidence table is a proposal pending owner review.
- `python -m data_pipeline eval-retrieval`: golden-set metrics, with an unfiltered control.

No LLM and no vector store are used. Results and limits: [ADR-009](./docs/adr/ADR-009-keyword-retrieval-with-fts5.md).

### Data layers

- **Bronze:** the permanent seed in `seed_data/seed-small/`, hashed in `bronze_manifest.json`.
- **Silver:** validated, masked tables in `database/copilot.sqlite3`, built by `data-pipeline/data_pipeline/silver/`.
- **Gold:** read-only models in `data-pipeline/data_pipeline/gold/`, starting with the dispute queue.

### Input validation (Pydantic)

Pydantic 2 validates data at each boundary. A row that fails validation raises `pydantic.ValidationError` (a `ValueError`) and nothing is written.

- `data-pipeline/data_pipeline/silver/models.py`: `TransactionIn` (every transaction insert, including live events) and `DisputeIn` (every dispute insert).
- `data-pipeline/data_pipeline/gold/models.py`: `QueueRequest`, `QueueSourceRow`, and `QueueItem`.
- Error messages hide rejected input values, so a rejected card token is not echoed into logs.

### On-demand document parsing

Set `LLAMA_CLOUD_API_KEY` in the repo-root `.env` file (see `.env.example`). Parse one stored PDF or image and save its masked Markdown to SQLite:

```powershell
cd D:\capstone\data-pipeline
python -m data_pipeline parse-document EVID-000002
```

This command uploads the selected source file to LlamaCloud. It is opt-in and processes one document per call; normal database builds do not upload documents. Seed documents whose stored metadata contains a masked PAN or email are refused. Only submit documents approved for external processing. The free-tier allowance and credit cost are controlled by LlamaCloud, so avoid parsing the full seed by default.

## Reference brief

See [the project brief](./docs/brief/AI-Powered_Payment_Fraud_and_Dispute_Operations_Copilot.pdf) for the full requirements, dataset guidance, evaluation criteria, and documentation expectations.
