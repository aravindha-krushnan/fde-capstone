# AI-Powered Payment Fraud and Dispute Operations Copilot

An operations copilot prototype for fraud and dispute analysts. It sits alongside an existing payment system: it ingests events and supporting documents, helps analysts investigate fraud alerts and chargebacks, and proposes consequential actions for authorized human approval.

This project does **not** process payments, act as a payment gateway, or make autonomous decisions to block accounts or merchants. Payment actions and external integrations are simulated in the prototype.

## Project status

The synthetic data generator is implemented as a Python CLI with starter-data and live-stream modes. A read-only dispute work queue is implemented as a CLI (`python -m copilot_app queue`): it lists open disputes from the SQLite seed ordered by source due date, with a configurable demo priority window (default 48 hours). The copilot API, analyst console, fraud scoring, dispute drafting, evidence search, and approval workflows remain planned work. Features should be marked as built only after implementation and verification; do not present design targets as measured results.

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

## Suggested repository layout

```text
capstone/
├── README.md
├── pyproject.toml
├── .env.example
├── .gitignore
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/                 # Cases, disputes, approvals, copilot endpoints
│   │   ├── models/              # Shared schemas and domain models
│   │   ├── ingestion/           # CSV, JSON/JSONL, text and document readers
│   │   ├── security/            # Masking, access checks and audit events
│   │   ├── fraud/               # Rules, ML scoring and alert correlation
│   │   ├── disputes/            # Evidence assembly, drafts and deadlines
│   │   ├── actions/             # Approval workflow and action simulator
│   │   ├── storage/             # Persistence and migrations
│   │   └── integrations/        # Mock payment, network and AI adapters
│   └── tests/
├── frontend/
│   ├── app.py                   # Analyst console (Streamlit is a quick prototype option)
│   └── pages/                   # Case queue, ring view, disputes and approvals
├── data/
│   ├── archive/
│   │   ├── old_Data/             # Archived samples; not read by the new generator
│   │   └── script_dataGenerator(old)/ # Legacy download helpers; not used
│   ├── generator_app/            # Synthetic seed and live transaction simulator
│   └── generated/                # Generated sources and the SQLite seed database
├── copilot_app/                  # Read-only dispute work queue (prototype CLI)
├── tests/                        # Generator and dispute queue tests
├── requirements.txt              # Pillow, used for scanned-image examples
├── evaluation/                  # Labelled examples, metrics and thresholds
├── docs/
│   ├── architecture.md
│   ├── data_generator.md
│   ├── requirements.md
│   ├── adr/                     # Architecture decision records
│   ├── scope-matrix.md
│   ├── risk-register.md
│   ├── release-notes.md
│   └── evidence/
└── .github/workflows/ci.yml     # Functional, security and quality gates
```

The existing `data/` folder may contain starter files that do not exactly match this suggested layout. Keep the original sources identifiable and document any generated or transformed copies.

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

The three original sample files are archived under `data/archive/old_Data/` and are **not inputs** to the synthetic generator:

- `paysim1_1000.csv`
- `complaints-2026-12-14_00_29.csv`
- `apache_1000.log`

The older `data/archive/script_dataGenerator(old)/` downloader scripts are archived and are not used by the new generator. The current generator creates mock data from scratch.

## Generate seed and live data

Requires Python 3.10 or later. From `D:\capstone`, install the image-generation dependency:

```powershell
python -m pip install -r requirements.txt
```

Generate the default linked starter dataset:

```powershell
python -m data.generator_app seed --profile small --seed 42 --as-of 2026-12-14T12:00:00Z
```

The command prints the run directory under `data/generated/`. The `small` profile creates 1,000 transactions, three labelled rings with 100 transactions each, 50 linked disputes, 50 complaints, 1,000 device events, 52 evidence documents, and 5 demo policies. It writes CSV, JSONL, XML, text/EML, PDF, and PNG examples and loads masked/normalized records into `copilot.sqlite3`.

The generated evidence and policies are deterministic learning fixtures, not LLM-generated or real company documents. The five policies demonstrate fraud-alert review, dispute evidence, privileged-action approval, sensitive-data/AI handling, and merchant-risk escalation. Their rules are illustrative and require review before any real use. The PNG files are scanned-style fixtures; OCR is not implemented yet. This synthetic-only approach differs from the PDF's public-data and LLM-generated-document recommendations; see [data_generator.md](./docs/data_generator.md) for the documented gaps.

To generate the brief-scale dataset instead, use `--profile brief`. That profile targets the approximate volumes in the PDF and can take longer and use more disk space.

To append simulated live transaction events to a seed run, use its printed directory:

```powershell
python -m data.generator_app stream --run-dir "data\generated\seed-small" --interval-seconds 1
```

The example uses the included starter dataset. If you generated a new timestamped run, replace the path with the directory printed by the `seed` command. The stream runs until stopped with Ctrl+C. For a bounded test, add `--count 10`. Each event is appended to `live/transactions.jsonl` and inserted through the same validated SQLite transaction writer. Live events do not contain evaluation labels.

Seed output is never overwritten: choose a new `--output-dir` for each run, or let the command create a timestamped directory. The generator inserts fabricated sensitive-value canaries into a small number of source documents for masking tests; those values are masked before they are stored in SQLite and must never be sent to a model or search index.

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

Run the tests from `D:\capstone`:

```powershell
python -m unittest discover -s tests -v
```

### Dispute work queue (read-only)

From `D:\capstone`, list open disputes from the starter seed, ordered by source `due_at`:

```powershell
python -m copilot_app queue --limit 20
python -m copilot_app queue --json --window-hours 24
```

- `--as-of` sets the reference time. It defaults to the database `as_of` metadata (2026-12-14T12:00:00Z for the starter seed), so output is reproducible.
- `--window-hours` sets the demo priority window. The default is 48 hours. This is a prototype setting for demonstration, not a card-network or regulatory deadline rule. Overdue items are flagged `OVERDUE`.
- The queue opens the database read-only and selects only dispute fields. It does not return card tokens, BIN/last4, IP, device, customer, or merchant identifiers.

### Input validation (Pydantic)

Pydantic 2 validates data at each boundary. A row that fails validation raises `pydantic.ValidationError` (a `ValueError`) and nothing is written.

- `data/generator_app/models.py`: `TransactionIn` (before every transaction insert, including the live stream) and `DisputeIn` (before every dispute insert).
- `copilot_app/models.py`: `QueueRequest` (CLI and function arguments), `QueueSourceRow` (each row read from SQLite), and `QueueItem` (each output row; extra keys are rejected).
- Error messages hide rejected input values, so a rejected card token is not echoed into logs.

The analyst console, approval queue, evidence search, and dispute drafting are not implemented yet. The copilot does not take any action against external systems.

## Reference brief

See `AI-Powered_Payment_Fraud_and_Dispute_Operations_Copilot.pdf` for the full requirements, dataset guidance, evaluation criteria, and documentation expectations.
