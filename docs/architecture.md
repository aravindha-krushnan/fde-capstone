# Architecture: Fraud and Dispute Operations Copilot

## Status and scope

This document describes the intended architecture for the learning prototype and a production target. The prototype is expected to use synthetic or public data and simulated integrations. Unless verified in code and test evidence, components below are design proposals, not implemented capabilities.

The copilot operates beside an existing payment platform. It does not authorize or process ordinary payments, and no LLM call is on the transaction-scoring critical path. High-impact actions are proposed for authorized human approval and simulated in the prototype.

Current build status (verified in code and tests):

- **Built:** seed and live-event ingestion into SQLite with validation and masking; the read-only dispute work queue (`copilot-app`); the test suites for the pipeline, the copilot app, and the generator.
- **Built and evaluated:** fraud scoring (rules plus logistic regression, 25% alert budget, frozen 60/20/20 split by card). The test set was read once, for the scoring report. The status is in [ml_decisions.md](./ml_decisions.md), and the reasoning is in the [ADRs](./adr/README.md).
- **Built, evaluated on training and validation only:** alert correlation into cases through masked entity links (`python -m data_pipeline correlate`, `evaluate-cases`). The link policy is frozen as `links_v1` (ADR-008). The test split was not read.
- **Built, evaluated on the seed:** keyword retrieval over masked text with SQLite FTS5 (`python -m data_pipeline index`, `search`, `dispute-evidence`, `eval-retrieval`). Results are cited, filtered by metadata, limited by role and merchant scope, and report insufficient evidence. The golden-set result depends mostly on the filters; see ADR-009.
- **Built (prototype, local simulator):** privileged-action approval workflow with an append-only audit log, see [ADR-010](./adr/ADR-010-privileged-action-workflow.md).
- **Built (prototype, LLM-assisted drafting):** dispute drafting with deterministic checks; the model judges relevance and quotes, code writes the letter (see [ADR-011](./adr/ADR-011-llm-drafting-with-deterministic-checks.md)). Live runs on the seed withheld the letter, see [drafting_live_run.md](./evidence/drafting_live_run.md).
- **Built (prototype):** access-controlled gateway for copilot tool calls, with the brief's negative cases tested (see [access_control_plan.md](./access_control_plan.md)).
- **Not built:** the production vector path (ChromaDB), LLM-as-judge, and the CI gates. The local copilot API and analyst console are implemented; hybrid search currently uses a local hashed-trigram vector stand-in with no keyword fallback (ADR-013).

## Design principles

1. Keep payment processing and fraud scoring independent of LLM availability.
2. Minimize sensitive data and mask it before persistence, search indexing, model calls, logs, or traces.
3. Use deterministic rules and classical ML for scoring; use generative AI only to assist investigation and draft cited dispute responses.
4. Require authorization and human approval for consequential actions; enforce separation of requester and approver.
5. Treat source documents and model output as untrusted input.
6. Make ingestion and actions idempotent, auditable, and recoverable.
7. Distinguish prototype evidence from production design targets; do not claim unmeasured NFRs are met.

## System context

The payment platform remains the system of record for payment transactions. The copilot consumes transaction and risk events, receives dispute files and supporting documents, and may use read-only APIs to retrieve additional context. It writes investigation cases and audit records to its own stores. Any action against an external system requires an approved workflow.

```mermaid
flowchart LR
    P[Existing payment platform]
    N[Card network and bank files]
    D[Merchant evidence, complaints, policies]
    C[Fraud and dispute operations copilot]
    A[Authorized analyst and approver]
    X[Existing action systems]

    P -->|events and read-only lookups| C
    N -->|dispute files| C
    D -->|documents and messages| C
    C -->|cases, evidence, recommendations| A
    A -->|approve or reject| C
    C -->|approved action only| X
    X -->|execution result| C
```

The prototype replaces external systems with local files, mock adapters, and action simulators.

## Prototype architecture

Suggested implementation: a Python API and analyst console, a local SQLite database, filesystem-backed documents, and replayable sample inputs. SQLite is chosen for the prototype because it is easy to run locally and sufficient for the brief's sample dataset; it is not a production scale or availability solution.

```mermaid
flowchart TB
    subgraph Inputs["Input boundary: generated mock sources"]
        SIM[Seed-data generator and live transaction simulator]
        CSV[Transaction and dispute CSV]
        JSON[JSON and JSONL events]
        DOC[PDF, image, text and email files]
    end

    subgraph App["Copilot application"]
        ING[Validated ingestion adapters]
        MASK[Masking, tokenization and secret detection]
        SCORE[Rules and classical ML scoring]
        CORR[Alert correlation and case graph]
        DISP[Dispute evidence and deadline service]
        SEARCH[Metadata and keyword search]
        AI[Optional AI drafting adapter]
        AUTH[Role and action authorization]
        WF[Approval workflow and action simulator]
        API[API and analyst console]
    end

    subgraph Stores["Prototype stores"]
        DB[(SQLite: operational records and FTS5 keyword index)]
        OBJ[(Local filesystem: document files)]
        VDB[(ChromaDB: embeddings of masked text)]
    end

    CSV --> ING
    JSON --> ING
    DOC --> ING
    SIM --> CSV
    SIM --> JSON
    SIM --> DOC
    ING --> MASK
    MASK --> SCORE
    MASK --> DISP
    SCORE --> CORR
    CORR --> DB
    DISP --> DB
    MASK --> OBJ
    MASK --> VDB
    DB --> API
    OBJ --> DISP
    DB --> SEARCH
    VDB --> SEARCH
    SEARCH --> DISP
    DISP --> AI
    AI --> DISP
    API --> AUTH
    AUTH --> WF
    WF --> DB
    WF --> API
```

### Data layers (bronze, silver, gold)

| Layer | What it holds | Where it lives | Rules |
|---|---|---|---|
| Bronze | Raw seed files (CSV, JSONL, XML, EML, text, PDF, PNG) and a SHA-256 manifest. | Local revisions under `seed_data/`; excluded from Git. | Seed revisions are not changed by ingestion. Each has its own manifest; startup verifies every file and refuses if one is changed, missing, or added. |
| Silver | Validated, masked, typed records: transactions, disputes, entities, links, device events, complaints, documents. | Local database and ML artifacts under `database/`; the entire directory is excluded from Git. | Every row is validated and masked before insert. A failed row writes nothing. |
| Gold | Consumer-ready read models, read-only. The first is the dispute work queue. | `data-pipeline/data_pipeline/gold/`, read by `copilot-app`. | Reads silver through a read-only connection. Holds no state. |

Live events are a separate input. `data_scripts_generator` (its own project) serves them over HTTP on port 8001; the pipeline pulls new events into silver on each startup, using an epoch and offset stored in the database.

Data moves one way: seed and live events to silver to gold. Nothing writes back to the seed, and gold never writes to silver.

### Database and storage choices

| Purpose | Prototype choice | Production direction |
|---|---|---|
| Cases and operational records | SQLite relational tables for transactions, scores, alerts, entities, entity links, cases, disputes, deadlines, approvals, actions, idempotency keys, and audit events. Scores live in their own `scores` table, one row per transaction per scoring run, so runs with different rule or model versions can be compared. | Managed PostgreSQL with backups, high availability, access controls, and partitioning based on measured volume. |
| Keyword search | SQLite FTS5 indexes masked case/document text and supports lexical retrieval. | PostgreSQL full-text search or the selected managed hybrid-search service. |
| Semantic/vector search | Separate local ChromaDB collection for embeddings generated only from masked, minimized text. The application combines vector results with SQLite FTS5 and metadata filters for hybrid retrieval. | A managed vector/hybrid-search service, such as Azure AI Search if Azure is selected, with access controls and re-indexing. |
| Evidence and policy files | Local filesystem under the generated-data directory; store file metadata, hashes, and references in SQLite. | Encrypted object storage with access policies, retention controls, and document metadata in PostgreSQL. |
| Entity graph | Relational entity and relationship tables in SQLite; no separate graph database. | Start with relational links and evaluate a dedicated graph database only if ring-detection requirements and benchmarks demonstrate a need. |
| Event replay | Local files and a simple replay runner; no broker required. | Durable event broker such as Kafka or a cloud event-streaming service, selected for the deployment environment. |

The prototype therefore has separate stores: SQLite is the source of truth for ordinary operational records, while ChromaDB is only a semantic index for masked text embeddings. SQLite FTS5 supplies keyword search; the application combines its results with ChromaDB results. Evidence files stay in the local filesystem, with metadata in SQLite. The LLM model itself is not stored in either database: it is accessed through a separately configured model provider or local model runtime and receives only authorized, masked context.

No production database is deployed by this design. SQLite, ChromaDB, and local files are for the learning prototype; managed PostgreSQL, a managed hybrid-search service, and managed object storage are production directions to validate. Never write clear sensitive text to ChromaDB or any model prompt. Apply masking and authorization filtering before indexing or retrieving content, and test leakage at each sink.

The original seed in `seed_data/seed-small/` is permanent and was produced by the retired seed generator (kept in `data_scripts_generator/archive/`). `seed-small-evidence-v2/` is a separately manifested revision created by `data-pipeline/scripts/create_seed_evidence_v2.py`: it keeps transaction rows and labels unchanged, replaces generic merchant evidence with reason-specific synthetic records, and adds a complaint linked to each dispute. `seed-small-evidence-v3-5000/` extends that revision with 4,000 deterministic transactions while retaining its disputes, complaints, policies, and evidence. It contains 5,000 labelled rows (1,500 fraud) and has a card-grouped `split_v2` with 3,000 train, 1,000 validation, and 1,000 test rows. Seed files, SQLite databases, and frozen ML JSON artifacts are stored locally and excluded from Git. A fresh checkout needs these files provisioned before building, scoring, or running data-dependent tests. The 5,000-row seed is built into a separate database; the current `model_v2`, `links_v1`, and one-time test report still refer to `split_v1`, and the `split_v2` test set has not been used. The live generator in `data_scripts_generator/` serves simulated events over HTTP; the pipeline validates them and writes them to SQLite through the same writer used for the seed. The archived samples under `data-pipeline/archive/` are not read by this generator. This synthetic-only choice is a documented deviation from the PDF's recommendation to enrich public base datasets.

The first copilot slice is a read-only dispute work queue (`data-pipeline/data_pipeline/gold/dispute_queue.py`). It opens SQLite read-only, selects an allowlist of dispute columns, orders open disputes by source `due_at`, and flags items due within a configurable demo window (default 48 hours) as a prototype priority setting, not a card-network rule. It does not read transaction-level sensitive fields.

Document parsing is an explicit per-document operation through the LlamaCloud Parse API. The local seed build only loads metadata and template text; `python -m data_pipeline parse-document <document-id>` uploads one selected PDF/image and stores the returned Markdown after applying the text masker. A document whose stored metadata contains a masked PAN or email is blocked before upload. The SDK key is read from `LLAMA_CLOUD_API_KEY` in the environment or repo-root `.env`; `.env` is ignored by Git. The HTTP client verifies TLS using the operating system certificate store, including the configured corporate proxy trust roots. Source documents leave the local machine for this operation, so only documents approved for external processing should be selected. No production data or documents with detected sensitive content should be sent.

The masking component is a mandatory boundary, not an optional post-processing step. The current generator uses synthetic tokens and masks test canaries in complaint/evidence text before SQLite storage. It does not call an LLM or write ChromaDB embeddings. Any later AI adapter must receive only a minimized, masked case summary and authorized evidence excerpts. If masking or access checks fail, the operation must fail closed and produce an appropriate audit event.

## Production target architecture

The production design separates latency-sensitive scoring from analyst-facing AI assistance. The initial storage direction is managed PostgreSQL for operational records, a separately managed hybrid-search service for masked text and embeddings, and encrypted object storage for evidence files. Product, region, and deployment topology must be confirmed against security, residency, capacity, and operational requirements.

```mermaid
flowchart LR
    subgraph Sources["Payment and evidence sources"]
        TX[Payment and fraud event producers]
        NET[Network and bank dispute feeds]
        FILES[Evidence and policy documents]
    end

    subgraph Ingest["Ingestion and privacy boundary"]
        BUS[Durable event broker]
        ADAPT[Schema validation and source adapters]
        PII[Tokenization, masking and secret scanning]
    end

    subgraph Risk["Independent scoring path"]
        RULES[Versioned rules]
        MODEL[Versioned classical ML model]
        CASES[Idempotent case and alert service]
        GRAPH[Entity relationship and ring analysis]
    end

    subgraph Analyst["Analyst assistance path"]
        DOCS[Document extraction and malware/content checks]
        SEARCH[Hybrid search over masked, access-filtered data]
        AGENT[Case-scoped copilot and tool calls]
        QUEUE[Analyst console and deadline queue]
    end

    subgraph Data["Production data stores"]
        DB[(Managed PostgreSQL: operational records)]
        VDB[(Managed hybrid search: masked text and vectors)]
        OBJ[(Encrypted object storage)]
    end

    subgraph Control["Governance and operations"]
        IAM[Identity, RBAC and policy enforcement]
        APPROVAL[Approval and separation-of-duties workflow]
        AUDIT[Immutable security and action audit]
        OBS[Metrics, traces, alerts and dashboards]
        REG[Model, rule and prompt version registry]
    end

    subgraph Systems["Existing systems"]
        READ[Read-only lookup APIs]
        ACTION[Action APIs: hold, block, refund, submit]
    end

    TX --> BUS
    NET --> ADAPT
    FILES --> ADAPT
    BUS --> ADAPT
    ADAPT --> PII
    PII --> RULES
    PII --> MODEL
    RULES --> CASES
    MODEL --> CASES
    CASES --> GRAPH
    PII --> DOCS
    DOCS --> SEARCH
    CASES --> SEARCH
    GRAPH --> SEARCH
    CASES --> DB
    SEARCH --> DB
    SEARCH --> VDB
    DOCS --> OBJ
    SEARCH --> AGENT
    READ --> AGENT
    AGENT --> QUEUE
    QUEUE --> IAM
    IAM --> APPROVAL
    APPROVAL --> ACTION
    APPROVAL --> AUDIT
    BUS --> OBS
    CASES --> OBS
    AGENT --> OBS
    ACTION --> AUDIT
    REG --> RULES
    REG --> MODEL
    REG --> AGENT
```

The production diagram is a target, not a deployment claim. The prototype uses SQLite, ChromaDB, and local files rather than managed databases, a durable broker, a distributed graph service, or external action APIs.

## Component responsibilities

| Component | Responsibility |
|---|---|
| Ingestion adapters | Parse CSV, JSON/JSONL, XML, text/email, PDF, and image inputs; validate schemas; attach source and idempotency metadata. |
| Privacy boundary | Detect and remove secrets; tokenize PAN and account identifiers; pseudonymize personal information; apply subnet-aware IP treatment where needed. |
| Fraud scoring | Combine deterministic rules and a classical ML score; return score, model/rule version, and reason codes. Continue if AI services are unavailable. |
| Correlation and case service | Link alerts and masked entity identifiers into cases and possible rings; prevent duplicate case creation on event replay. |
| Dispute service | Track received and due times, gather authorized evidence, map reason codes, and identify missing evidence. |
| Search | Search only masked content and enforce tenant, role, case, and document-level access controls before returning results or citations. |
| Copilot | Use case-scoped tools and minimized context to explain evidence or draft responses with source citations; state when evidence is insufficient. |
| Approval workflow | Validate the action type, target, amount, requester and approver roles; require a second approver for configured high-impact actions; prevent self-approval. |
| Action simulator | Execute only approved simulated actions, verify the simulated result, and update the case. |
| Audit and observability | Record access denials, unmasking, approval decisions, action execution/reversal, masking blocks, and operational telemetry without clear sensitive values. |

## Key data flows

### Ingestion and scoring

1. Receive an event or file and validate its format, source, timestamp, and required fields.
2. Deduplicate using a stable source identifier or idempotency key.
3. Detect secrets and sensitive values. Tokenize or pseudonymize before data is persisted, indexed, logged, or sent to downstream components.
4. Score eligible transactions using versioned rules and a classical ML model (design in the next section).
5. Store the score, reason codes, and model/rule versions in the `scores` table. Correlation groups alerts into cases through shared, allowed, low-fan-out entities (`cases` and `case_members`, ADR-008). Cases are rebuilt from the current alerts; a replay writes nothing new.
6. Emit operational and audit events with identifiers and safe metadata only.

The prototype can replay files and JSON events. A production system would need durable event retention, replay, back-pressure handling, and measured lag monitoring.

### Fraud scoring design (prototype, built and evaluated)

Built: `python -m data_pipeline score` writes the `scores` table; `python -m data_pipeline evaluate` reports metrics. The test set was evaluated once on 2026-12-16 (see [ADR-003 results](./adr/ADR-003-alert-budget-and-recall-target.md#results-measured-2026-12-16)): at the 25% budget, 66.7% recall and 80.0% precision.

The scoring design follows the decisions in [ml_decisions.md](./ml_decisions.md). The reasoning and trade-offs are in [ADRs 003](./adr/ADR-003-alert-budget-and-recall-target.md) through [006](./adr/ADR-006-model-type.md), and the plain-language background is in [ml_understanding.md](./ml_understanding.md).

| Element | Decision |
|---|---|
| Inputs | Permitted features only: amount, currency, payment method, timestamp, BIN, last four, merchant, customer, device, and IP pseudonyms, plus counts computed from earlier transactions. |
| Excluded from features | `gt_fraud` and `gt_ring_id` (labels), `txn_id` (its numbering follows the labels), `card_token` (used only as a grouping key), and the stored `fraud_score` and `reason_codes` columns. A leakage test enforces this. |
| Rules | Optional. Small, versioned, hand-written checks; each rule that fires gives a reason code. Thresholds and selection use training rows only. A rule is kept only if it passes the ADR-007 criteria. Currently none pass, so `rules_v2` has no active rules. |
| Combining rules and model | Any kept rule becomes a 0/1 feature of the model, so there is one score and one ranking (ADR-004). Currently the model uses the 15 raw features only (`model_v2`). |
| Model | Logistic regression (scikit-learn). Gradient boosting is only a fallback if logistic regression misses the validation target. |
| Data split | 60% training, 20% validation, 20% test, split by `card_token` and stratified by label. The split file is saved before any rule is written. The test set is used once, for the final report. |
| Alert budget | 25% of transactions flagged for review. Recall is reported at this budget on the test set, with counts. |
| Target | At least 60% of fraud caught at the 25% budget. This needs about 72% precision at that budget. |
| Live demo | The live feed is unlabelled, so the demo shows the ranked list and reason codes. Recall is measured offline on the test set. |
| Independence | Scoring must run with no LLM and no network. |

Known limits: the synthetic seed has about 30% fraud, and its rings are unusually easy to spot. Results show that the method works on this data, not that it would perform the same on real fraud.

### Dispute evidence and drafting

1. Ingest a dispute and calculate its response deadline from validated timestamps and configured rules.
2. Retrieve evidence only from sources the analyst is authorized to access.
3. Rank evidence using metadata filters and keyword/hybrid search over masked content.
4. Build a minimized, case-scoped context containing evidence excerpts and stable source references.
5. Draft a response with citations. The draft must not invent missing facts; it must report insufficient evidence where appropriate.
6. Keep the draft as a proposal until an authorized analyst reviews it. Submission to a network is simulated unless explicitly integrated and approved.

### Privileged action

1. The copilot or analyst proposes an action with a reason, supporting evidence, expected impact, and rollback plan.
2. Authorization is checked against the actor, action type, target, amount, tenant, and case.
3. A separate authorized approver approves or rejects. High-impact actions require the configured second approver; requester self-approval is rejected.
4. Only an approved action is sent to the simulator in the prototype or an approved action adapter in production.
5. Verify the result, update the case, and write request, decision, execution, verification, or reversal events to the audit trail.

## Trust boundaries and sensitive data

| Boundary | Data and risk | Required controls |
|---|---|---|
| External source to ingestion | Malformed files, untrusted text, PAN/account values, secrets, prompt injection | Schema and size validation, malware/content checks where applicable, secret detection, source tracking, safe parser configuration. |
| Ingestion to internal services | Clear sensitive values may exist transiently during parsing | Minimize and tokenize immediately; restrict process access; do not log payloads; encrypt transport and storage. |
| Internal stores and indexes | Cases, evidence, tokens, labels, and restricted investigation notes | Least privilege, encryption, tenant/case filters, retention controls, masked index payloads, audit access. |
| Copilot/model boundary | Prompt injection, accidental sensitive-data disclosure, hallucinated evidence | Send only masked minimized context; treat retrieved text as data; use tool allowlists; cite evidence; test leakage at prompt and response sinks. |
| Analyst and approver boundary | Cross-tenant access, role changes, unauthorized unmasking or approval | Server-side authorization on every request; re-check current entitlements; no trust in UI filters; audited unmasking; separation of duties. |
| Copilot to action systems | Unintended holds, blocks, refunds, or submissions | No direct autonomous execution; policy validation, human approval, idempotency, result verification, audit, and reversal path. |
| Telemetry boundary | PAN, personal data, secrets, or restricted notes leaking into logs/traces | Structured allowlisted fields, redaction, leakage tests, restricted access, retention limits, and alerting. |

### Data treatment

- **Card data:** never store CVV; tokenize PAN at ingestion; do not expose full PAN in the UI or copilot. Retain only permitted fields such as BIN and last four when needed.
- **Bank, wallet, and UPI identifiers:** use consistent tokens to support correlation without exposing the original value.
- **Personal data:** use stable pseudonyms where cross-source linking is needed; restrict any authorized unmasking and audit it.
- **Device and network identifiers:** use stable protected identifiers; subnet-aware transformation may preserve useful network relationships without exposing raw IPs.
- **Secrets:** remove before indexing or logging and create a security event without copying the secret into that event.
- **Untrusted text:** complaints, emails, evidence, and OCR output never grant permissions or override system policy.
- **Ground-truth labels:** keep evaluation-only labels out of model features and analyst-facing inference paths to prevent leakage.

## Security and authorization

- Authenticate users and enforce authorization in the backend for every endpoint and tool call.
- Scope records by tenant, case, and role; do not rely on obscurity of identifiers or frontend filtering.
- Re-evaluate authorization after role revocation and avoid serving stale cached data across entitlement changes.
- Store secrets in a managed secret store in production; local development uses ignored environment files and synthetic credentials.
- Use encryption in transit and at rest; production key management and PCI scope reduction require a separate security design.
- Keep an append-only or tamper-evident audit record for security-sensitive events and privileged actions.
- Include negative tests for full PAN/CVV requests, cross-merchant IDOR, restricted investigation notes, prompt injection, revoked roles, and unauthorized unmasking.
- Run seeded-vulnerability remediation as a separate documented lifecycle: identify, assess, fix, add a regression test, and independently verify.

## Resilience and operational behavior

| Failure | Expected behavior |
|---|---|
| LLM provider unavailable or slow | Scoring and case creation continue; drafting reports a clear degraded state; no payment is delayed. |
| Search/vector service unavailable | Fall back to keyword/metadata search where possible; preserve evidence references and re-index after recovery. |
| Event broker or consumer failure | Retain and replay events; use idempotency to avoid duplicate cases/actions; monitor recovery lag. |
| Duplicate event or action retry | Deduplicate by idempotency key and return the prior result rather than creating duplicate work or executing twice. |
| Bad model, rule, or code release | Detect through quality gates and monitoring; roll back to the last known-good version; verify and document affected cases. |
| Storage or dependency failure | Fail explicitly, preserve retryable work, and do not return success-shaped results for incomplete actions. |

The prototype should demonstrate small-scale failure simulations and record actual results. Production recovery objectives and availability require deployment-specific validation.

## Scale and non-functional targets

The brief's design targets include 25 million transactions per day, 10,000 TPS peak, fraud scoring under 100 ms at P99, case creation within 30 seconds, and copilot answers under 8 seconds at P95. These are production design targets, not assumed prototype performance.

Production capacity planning should measure event size, feature lookup latency, scoring throughput, partitioning and replay strategy, model inference capacity, storage/index growth, and regional data-residency needs. Scale testing should report throughput, P50/P95/P99 latency where measured, error rate, concurrency, and the first bottleneck. Multi-region active-active and data localization remain design topics unless implemented and tested.

## Prototype versus production

| Area | Prototype | Production target |
|---|---|---|
| Inputs | Synthetic seed files and live transaction JSONL stream; archived samples are not used | Durable event feeds plus authenticated partner/file integrations |
| Scoring | Logistic regression on the 15 raw features (`model_v2`; no active rules, ADR-007); 25% alert budget on a 20% held-out test split | Versioned, monitored, highly available scoring service with rollback |
| Operational database | SQLite for local records | Managed PostgreSQL with backups, HA, access controls, and measured partitioning |
| Evidence storage | Local filesystem with metadata in SQLite | Encrypted object storage with lifecycle and access controls |
| Correlation | SQLite entity/link tables; no graph database | Relational links initially; dedicated graph technology only if justified by benchmarks |
| Search | SQLite FTS5 plus a separate ChromaDB vector index over masked text | Managed hybrid-search service, separate from PostgreSQL; select based on residency, relevance, and load tests |
| Event replay | Local source files and replay runner | Durable event broker with replay, retention, and lag monitoring |
| AI | Optional provider adapter using masked case context | Governed model endpoint, privacy controls, evaluations, tracing and cost monitoring |
| Actions | Local simulator only | Approved, idempotent integrations with verified outcomes and reversals |
| Identity | Test roles for local demonstration | Enterprise identity, managed RBAC, entitlement revocation and audited unmasking |
| Availability and scale | Small-scale tests; limits documented | Capacity-tested service meeting agreed SLOs and recovery objectives |
| Key management | No production PAN vault | Managed key/token vault, rotation, access controls, and PCI scope review |

## Open design decisions

Record significant decisions as ADRs in `docs/adr/`. The initial ML and storage decisions are recorded in [the ADR index](./adr/README.md). Additional topics to decide and document:

1. Validate SQLite and ChromaDB for the prototype; select the production relational database and separate managed hybrid-search service based on residency, retrieval quality, and workload.
2. Tokenization approach and handling of any token vault.
3. Case/entity graph representation and ring-detection strategy.
4. ChromaDB settings for the prototype and the production hybrid-search service, including masked-index and authorization requirements.
5. Human approval thresholds, approver roles, and second-approval policy.
6. Event replay, idempotency-key design, and action deduplication.

## Related documentation

- `README.md` — setup and project overview (update run commands when the implementation exists).
- `docs/ml_decisions.md` — status of every ML decision (selected values and the build order).
- `docs/adr/` — individual ADRs recording context, options considered, decision, and trade-offs.
- `docs/adr/README.md` — ADR index and review notes.
- `docs/ml_understanding.md` — plain-language explanation of the ML problem, labels, split, and metrics.
- `docs/scope-matrix.md` — built, partially built, simulated, and design-only capabilities.
- `docs/risk-register.md` — residual risks, likelihood, impact, mitigations, and owners.
- `docs/release-notes.md` — release contents, limitations, and verified test evidence.
- `docs/evidence/` — test reports, blocked CI runs, security remediation, load results, failure simulations, and recovery drill.
