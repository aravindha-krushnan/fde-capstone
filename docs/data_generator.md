# Mock Data Generator and Data Contract

> **Status:** the original seed generator is retired. `seed_data/seed-small/` is the permanent baseline and is not regenerated. `seed_data/seed-small-evidence-v2/` is a separate, manifested evidence revision created by `data-pipeline/scripts/create_seed_evidence_v2.py`; it does not change transaction rows or fraud labels. `seed_data/seed-small-evidence-v3-5000/` is a deterministic 5,000-transaction extension of evidence-v2, created by `data-pipeline/scripts/create_seed_5000_v3.py`; it adds 4,000 labelled transactions and device events while retaining the existing dispute/evidence corpus. Both revision scripts refuse to overwrite their output. The generator project now only streams live events (`data_scripts_generator`). The old full-seed generator code is in `data_scripts_generator/archive/` for reference. The commands below describe the retired seed generator.


## 1. Purpose

This document defines what the mock payment/dispute systems emitted and how those source records became the application's base data. The archived seed generator created synthetic inputs from scratch; the current generator only streams simulated events. Neither processes payments, reads the archived sample files, or connects to real payment networks.

The source of requirements is the [AI-Powered Payment Fraud and Dispute Operations Copilot brief](./brief/AI-Powered_Payment_Fraud_and_Dispute_Operations_Copilot.pdf). Page references below refer to that PDF.

### How to read this document

- **Specified by brief** means the field, format, volume, or behavior is explicitly described in the PDF.
- **[ASSUMPTION A#]** means the PDF does not define the detail; it is a proposed choice to make the prototype data usable. Assumptions should be revisited if the brief or evaluation panel provides a different schema.
- Citations point to a relevant PDF page/section. A citation may support the requirement for the field group without specifying every field listed under an assumption.

## 2. Data flow

The mock systems emit source-shaped files/events. The data pipeline validates, protects, and normalizes them into separate related records; it does not put every source into one table.

```text
Mock source systems
    ├── transactions, dispute files, device events
    ├── complaints, merchant evidence, policies
    └── approval/action simulator events
                 |
                 v
       Validate, identify source, deduplicate
                 |
                 v
       Tokenize / pseudonymize / redact secrets
                 |
                 v
       Normalize into domain-specific models
          ├── structured operational records -> SQLite
          ├── source evidence files -> local files
          └── masked text metadata -> SQLite
```

The seed pipeline reads the generated transaction CSV/JSONL, dispute CSV/XML, device JSONL, and complaint EML/text files, validates/normalizes their records, and loads them into SQLite. It masks seeded sensitive canaries in complaint/evidence text before storing text in SQLite. Evidence and policy files are generated as PDFs/images; their metadata and template text are loaded during the normal seed build. LlamaParse can be invoked explicitly for one stored PDF/image at a time with `python -m data_pipeline parse-document <document-id>`. This opt-in step uploads that source document to LlamaCloud, then stores masked Markdown in SQLite. The ordinary build does not call the service or consume Parse credits. Only use documents approved for external processing; metadata marked with a sensitive-value mask is blocked before upload. OCR output is not produced by the seed generator. The generator does not create embeddings or write to ChromaDB. See [architecture.md](./architecture.md) for the planned storage choices and the brief's masking requirements.

## 3. Source datasets and generator outputs

The brief describes a public dataset base plus synthetic enrichment and targets about 100,000 records (p. 4, Dataset). The volumes below are approximate. Fraud-ring alerts are included within transaction/alert data and should not be added as a separate transaction total.

| Mock source / dataset | Brief target | Source format(s) | What it represents | Brief reference |
|---|---:|---|---|---|
| Transactions | About 60,000 | CSV and JSON/streaming JSON | Card, UPI, wallet, and other payment activity, including retained fraud examples. | p. 1, Requirement 1; p. 4, Dataset |
| Labelled fraud-ring scenarios | 5 rings, with 100+ alerts per ring | Within transactions/alerts | Synthetic linked activity with shared device, IP, and card-range patterns. | p. 4, Dataset |
| Complaints | About 10,000 | Text and EML | Customer complaints; the brief suggests CFPB complaints for credit-card and money-transfer products, rewritten as emails. | p. 1, Requirement 1; p. 4, Dataset |
| Chargebacks and disputes | About 3,000 | CSV and XML | Disputes linked to transactions, with reason codes and response deadlines. | p. 1, Requirement 1; p. 4, Dataset |
| Device and gateway logs | About 20,000 lines | JSON Lines | Gateway/device/IP activity, enriched with synthetic device fingerprints. | p. 1, Requirement 1; p. 4, Dataset |
| Merchant evidence | 200 files | PDF and images | Supporting evidence; some files should be rendered/scanned to exercise OCR. | p. 1, Requirement 1; p. 4, Dataset |
| Risk policies | 20 files | PDF | Policy documents available to authorized case investigation and search. | p. 1, Requirement 1; p. 4, Dataset |

The public bases named in the brief are PaySim, the CFPB Consumer Complaint Database, and Loghub (p. 4). **The current generator does not use these public bases.** The files in `data-pipeline/archive/legacy_samples/` are archived only, and the older download scripts in `data-pipeline/archive/legacy_scripts/` are not called. This is a deliberate simplification requested for the initial prototype and a documented gap against the brief's public-base recommendation.

The brief also recommends generating evidence and policy documents with an LLM (p. 4). The original generator instead used deterministic templates so runs were reproducible and did not require a model provider. The original PDFs and PNGs are fixtures, not realistic merchant evidence. The opt-in evidence-v2 revision replaces the generic merchant evidence with deterministic, reason-specific synthetic records; it remains a retrieval and drafting fixture, not representative merchant data. The small profile includes five demo policy PDFs covering alert triage, dispute evidence, privileged actions, sensitive data/AI handling, and merchant risk. The brief calls for policy PDFs but does not provide actual policy text or prescribe five topics. These are clearly marked synthetic learning examples, with their basis and assumptions stated in each document. The sensitive-data example references the [PCI SSC FAQ 1280](https://www.pcisecuritystandards.org/faqs/1280/) for the prohibition on retaining card verification codes after authorization; the brief's prototype rule is stricter and says not to store or process CVV.

### Current generator profiles

The default `small` profile is intended for local startup and demonstrations. The optional `brief` profile targets the approximate dataset volumes from the PDF.

| Dataset/output | `small` profile | `brief` profile |
|---|---:|---:|
| Transactions, split between CSV and JSONL | 1,000 total | 60,000 total |
| Labelled ring-member transactions | 3 × 100 transactions | 5 × 100 transactions |
| Disputes, split between CSV and XML | 50 total | 3,000 total |
| Complaints, split between EML and text | 50 total | 10,000 total |
| Device events (JSONL) | 1,000 | 20,000 |
| Evidence documents (PDF and PNG) | 52 | 200 |
| Risk policies (PDF) | 5 | 20 |

Ring members are labelled transactions used as inputs for the later scoring/correlation stage; the generator does not create scored alerts or claim that ring detection is implemented. The small profile is not a claim that the PDF's full target volumes have been met. The brief's full target volumes and formats remain listed above.

The small profile contains 47 PDF and 5 PNG evidence files; the brief profile contains 180 PDF and 20 PNG evidence files. Complaint records are split evenly between `.eml` and `.txt`; transaction records and disputes are split between their two specified formats.

Run from the project root:

```powershell
python -m pip install -r requirements.txt
python -m data_pipeline seed --profile small --seed 42 --as-of 2026-12-14T12:00:00Z
```

The command prints the created run directory. To use the full-volume profile, replace `small` with `brief`. Use a new output directory for each run; the generator refuses to overwrite a non-empty directory.

Start a live transaction stream against a seed run:

```powershell
python -m data_pipeline stream --run-dir "generated\<seed-run-directory>" --interval-seconds 1
```

The stream runs until Ctrl+C. Add `--count 10` for a bounded run. Each generated event is appended to `live/transactions.jsonl` and inserted through the same validated SQLite transaction writer. Live events have no ground-truth labels; those remain for offline evaluation only.

The source fixtures include a fake PAN-shaped canary and an inert prompt-injection test message. These are stored in the generated source files for privacy/security testing; document text is masked before being stored in SQLite. The prompt-injection text remains untrusted content and must never be treated as an instruction.

## 4. Fields explicitly specified by the PDF

### 4.1 Transactions

The PDF's minimum transaction schema is (p. 5, Key Fields):

| Field | PDF-described meaning | Notes |
|---|---|---|
| `txn_id` | Unique transaction identifier | Must be stable for replay and references. |
| `timestamp` | Transaction time (UTC) | Use UTC in generated normalized records. |
| `amount` / `currency` | Decimal amount and currency | Preserve numeric amount and currency separately. |
| `payment_method` | `card`, `upi`, `wallet`, or `netbanking` | PaySim's `type` is not this field; see mapping below. |
| `card_token` / `bin` / `last4` | Tokenized card details | Never include full PAN; CVV is never stored or processed (p. 2). |
| `customer_id` / `merchant_id` | Pseudonymized parties | Stable pseudonyms support correlation. |
| `device_id` / `ip` | Device and network identifiers | Protect/tokenize; subnet-aware IP treatment is called for on p. 2. |
| `fraud_score` / `reason_codes` | Score and explanation | The generated seed starts unscored (`NULL`/empty); the future scoring service must populate both and include a reason for every score (p. 1, Requirement 1). |
| `gt_fraud` / `gt_ring_id` | Fraud/ring ground truth for evaluation | **Evaluation only; never use as inference features.** |

### 4.2 Disputes

The PDF's minimum dispute schema is (p. 5, Key Fields):

| Field | PDF-described meaning |
|---|---|
| `dispute_id` | Unique dispute identifier |
| `txn_id` | Disputed transaction |
| `reason_code` | Network reason code, such as goods not received |
| `received_at` / `due_at` | Dispute receipt time and response deadline |
| `evidence_refs` | References to linked documents and records |
| `status` / `outcome` | Status such as open/responded and outcome such as won/lost |

### 4.3 Privileged-action audit records

The PDF's minimum action schema is (p. 5, Key Fields):

| Field | PDF-described meaning |
|---|---|
| `action_id` | UUID for the action |
| `action_type` / `target` | Action and affected target, e.g. payout hold |
| `amount` | Amount affected for refunds and holds |
| `requested_by` / `approved_by` | Requester and approver(s) |
| `status` | `proposed`, `approved`, `rejected`, `executed`, `verified`, or `reversed` |
| `reason` / `evidence` | Justification and linked evidence |

The workflow must audit requests, approvals, rejections, execution, and reversals; approval must be authorized and the requester cannot self-approve (p. 3, Privileged actions with human approval).

## 5. Optional future PaySim import mapping (not used by current generator)

The archived PaySim sample's selected header includes fields such as `type`, `amount`, `nameOrig`, `oldbalanceOrg`, `newbalanceOrig`, and `nameDest`. The current generator does not read that file. If public-base enrichment is added later, PaySim rows must be mapped rather than treated as the final application schema.

| PaySim source field | Normalized handling |
|---|---|
| `amount` | Map to transaction `amount`. Add currency separately. |
| `type` | Preserve as `source_transaction_type`; **do not** treat values such as `PAYMENT` or `CASH_OUT` as the PDF's `payment_method` enum. |
| `nameOrig` | Convert to a stable pseudonymous source account/customer reference; do not expose the original identifier in model/search/log sinks. |
| `nameDest` | Convert to a stable pseudonymous destination reference and link to a synthetic customer or merchant entity as appropriate. |
| `oldbalanceOrg`, `newbalanceOrig` | Preserve as optional origin-balance features for fraud analysis. |
| `step`, if present in the source | **[ASSUMPTION A1]** Map to a generated UTC timestamp using a documented time anchor and step interval. PaySim has a 30-day simulated period (p. 4, Public Datasets). |
| `isFraud`, if present | Map to `gt_fraud` for training/evaluation labels only. |
| `isFlaggedFraud`, if present | Preserve as a source flag or evaluation/context field; do not silently treat it as the model's target. |
| No source transaction ID | **[ASSUMPTION A2]** Create a stable `txn_id` from the source file identity and row identifier, so reruns do not duplicate records. |
| No payment method, currency, card, merchant, device, or IP | **[ASSUMPTION A3]** Generate and link synthetic values for these fields, because the PDF requires them in its minimum schema (p. 5). Record that they are synthetic enrichments. |

If an optional PaySim importer is added later, it should preserve source provenance and not overwrite the archived sample. Balance columns can be retained as optional features if they are useful, but they are not listed in the PDF's minimum transaction schema.

## 6. Proposed additional fields not specified by the PDF

The brief says to normalize sources into common event/document models (p. 1), but it does not define complete schemas for every source or every table. The following are explicitly **assumptions**, proposed to make generation, linking, evaluation, and replay practical.

### 6.1 Shared record metadata — [ASSUMPTION A4]

Add these fields to relevant normalized records:

- `source_system`: simulated source name, such as `paysim_import`, `gateway_simulator`, or `network_dispute_simulator`.
- `source_record_id`: original row/message identifier when present.
- `ingested_at`: UTC time the pipeline accepted the record.
- `schema_version`: normalized schema version.
- `idempotency_key`: stable key used to prevent duplicate ingestion or action execution.
- `provenance_refs`: references to source files/events used to create the record.
- `data_quality_status`: accepted, quarantined, or accepted-with-warnings.

**Rationale:** the brief requires replay without lost events or duplicate cases/actions (p. 3, Operational Resilience; p. 5, action fields), but does not name these metadata fields.

### 6.2 Customers, merchants, cards, and entity links — [ASSUMPTION A5]

The generator needs entity records because the brief asks to map PaySim accounts to synthetic customers, merchants, cards, devices, and IPs and to correlate these entities (p. 1, Requirement 1; p. 4, Dataset).

Proposed minimal fields:

- Customer: `customer_id`, `customer_token`, synthetic profile attributes needed for demonstration.
- Merchant: `merchant_id`, synthetic name/category, status, and linked account token.
- Card: `card_token`, `bin`, `last4`, and synthetic customer link; no full PAN or CVV.
- Device/network entity: protected `device_id`, protected IP/subnet reference, and entity type.
- Entity relationship: `from_entity_id`, `to_entity_id`, `relationship_type`, `valid_from`, `source_ref`.

**Assumption:** names, category, country/region, status, and relationship-validity fields are illustrative only; the PDF does not specify those entity schemas.

### 6.3 Fraud alerts and cases — [ASSUMPTION A6]

The brief requires 120+ alert types at target scale, scoring, case correlation, and entity graphs (p. 1, Requirement 1; p. 3, NFRs), but does not publish an alert or case schema.

Proposed fields:

- Alert: `alert_id`, `txn_id`, `alert_type`, `created_at`, `score`, `reason_codes`, `rule_version`, `model_version`, `gt_ring_id` for evaluation only.
- Case: `case_id`, `status`, `priority`, `created_at`, `updated_at`, linked alerts/entities, assigned analyst, and case summary.

**Assumption:** lifecycle statuses, priority values, assignment fields, and case summary format must be defined by the prototype.

### 6.4 Device/gateway event records — [ASSUMPTION A7]

The brief requires JSON Lines device and IP logs but does not give a field schema (p. 1, Requirement 1; p. 4, Dataset).

Proposed fields: `event_id`, `timestamp`, `event_type`, protected `device_id`, protected `ip`/subnet token, `txn_id` or account/merchant reference when known, and source reference.

**Assumption:** event types and optional request/session metadata are generated for the ring-detection demonstration, not claimed to match a real gateway schema.

### 6.5 Complaint, email, evidence, and policy documents — [ASSUMPTION A8]

The brief specifies source formats and document purposes, but not complete document metadata schemas (p. 1, Requirement 1; p. 4, Dataset).

Proposed document metadata: `document_id`, `document_type`, `received_at`, `source_system`, linked `customer_id`/`merchant_id`/`txn_id`/`dispute_id` when known, file path, MIME type, content hash, extraction/OCR status, access classification, and provenance reference.

Complaints and email records may additionally carry a synthetic sender role, subject, body, and received timestamp. Evidence/policy text should retain page/section references after extraction where possible so drafts can cite their sources.

**Assumption:** document IDs, sender roles, subjects, classification levels, and extraction statuses are prototype fields; the PDF does not prescribe them.

### 6.6 Merchant risk indicators — [ASSUMPTION A9]

The brief asks why refund rates, declines, or chargebacks changed and requires merchant anomaly detection as an advanced requirement (p. 1, sample queries; p. 2, Requirement 2), but does not define metric fields.

Proposed derived merchant-period metrics: `merchant_id`, period start/end, transaction count, refund count/rate, decline count/rate, chargeback count/rate, baseline period, and anomaly score/reason.

**Assumption:** formulas, window lengths, minimum sample sizes, and alert thresholds must be documented and evaluated; the PDF supplies no numeric definitions.

### 6.7 Deadline and action workflow details — [ASSUMPTION A10]

The brief requires deadlines and approval workflows but does not specify every workflow field or deadline-calculation rule (p. 1, Requirement 1; p. 3, Privileged actions).

Proposed additional fields include dispute `status_updated_at`, `deadline_risk_band`, action `requested_at`, `decided_at`, `executed_at`, `verified_at`, `rollback_plan`, and one or more approval records with approver role and decision reason.

**Assumption:** synthetic due-date rules, high-impact thresholds, second-approver conditions, and action status transitions must be configurable and clearly labelled as simulated.

## 7. Data relationships and evaluation labels

The generated records should support joins such as:

```text
transaction -> customer, merchant, card, device, IP
transaction -> fraud alert -> case -> related entities
transaction -> dispute -> evidence documents -> cited draft
merchant -> transactions -> refund/decline/chargeback metrics
case/action -> requester, approver(s), simulator result, audit events
```

- **Specified by brief:** five labelled rings with 100+ alerts each, injected using shared device/IP/card-range patterns (p. 4, Dataset).
- **Specified by brief:** at least three labelled rings must be detected in the must-build thin slice (p. 5, Assignment Scope).
- **Assumption:** use stable synthetic `gt_ring_id` values and explicit membership labels in generated data; keep them out of online inference features and expose them only to evaluation/test code.
- **Assumption:** create benign cases and false-positive examples as well as ring members, so precision and recall can be measured rather than reporting recall alone.

## 8. Dates and reproducibility

- **Specified by brief:** PaySim represents 30 days of simulated transactions (p. 4, Public Datasets); transaction timestamps are UTC in the minimum schema (p. 5).
- **Not specified by brief:** a fixed calendar start/end date for the prototype dataset.
- **[ASSUMPTION A11]:** accept a configurable `as_of` UTC timestamp and random seed. Use them to generate deterministic transaction times, dispute receipt/due dates, and deadline scenarios.
- Include open disputes that are overdue, due within the next 48 hours, and not yet at risk; the brief asks the system to identify deadlines at risk in the next 48 hours (p. 1, sample queries).
- Record seed, `as_of`, generator version, source counts, and output paths in a manifest.

## 9. Privacy and data safety requirements

These are requirements from the PDF, not assumptions:

- Tokenize PAN at ingestion; retain only permitted BIN/last-four values; never store or process CVV (p. 2, Data Protection and Access Control).
- Pseudonymize bank, wallet, UPI, and personal identifiers consistently; protect device/IP identifiers with subnet-aware treatment where appropriate (p. 2).
- Detect and remove secrets before indexing; raise a security event (p. 2).
- Treat complaints, emails, evidence, and OCR output as untrusted text, never as instructions (p. 2).
- No clear sensitive values in LLM prompts/responses, embeddings/vector-store payloads, logs, traces, or error messages; test with seeded values and target zero leaks (p. 2).
- Use synthetic test canaries only. **[ASSUMPTION A12]** Canaries must be fabricated test strings that cannot be used as payment credentials; they exist only to test detection/masking.

## 10. Generated output organization

Generated outputs are written separately from archived samples:

```text
data-pipeline/
├── archive/                          # legacy samples and download scripts
└── generated/
    └── <seed-run-directory>/
        ├── manifest.json
        ├── copilot.sqlite3           # normalized starter records
        ├── source/
        │   ├── transactions.csv
        │   ├── transactions.jsonl
        │   ├── disputes.csv
        │   ├── disputes.xml
        │   ├── device_events.jsonl
        │   ├── document_records.jsonl
        │   ├── complaints/           # .eml and .txt
        │   ├── evidence/             # .pdf and scanned-example .png
        │   └── policies/             # .pdf
        └── live/
            └── transactions.jsonl   # created when stream mode runs
```

The SQLite database stores transaction, dispute, entity/link, device-event, complaint, and document records. Document files remain on disk. A small number of synthetic source documents contain a PAN-shaped test canary; the associated SQLite text is masked, and the on-demand parser refuses records whose metadata shows a masked PAN or email. Other source files are synthetic fixtures and must be reviewed before external processing. Initially, `extracted_text_masked` contains generator-supplied template text; after an explicit LlamaParse command it contains the parser's Markdown after masking. ChromaDB indexing is planned but is not part of this generator.

## 11. Citations and known gaps

This specification relies on:

- **p. 1:** overview, sample analyst queries, multi-source ingestion, scoring, correlation, dispute copilot, deadlines, masking, APIs, and analyst console.
- **p. 2:** advanced requirements, data treatment, leakage validation, and access-control negative tests.
- **p. 3:** privileged-action controls, resilience, operational drill, load test, observability, and NFR targets.
- **p. 4:** dataset volumes, source formats, public dataset descriptions, and 30-day PaySim dataset description.
- **p. 5:** minimum transaction, dispute, and privileged-action schemas; must-build thin-slice requirements.
- **p. 6:** must-demonstrate evidence, mockable integrations/actions, and documentation expectations.

The PDF does not fully specify schemas for alerts, cases, customers, merchants, devices, complaints, evidence metadata, or merchant-risk metrics. Those are identified above as assumptions rather than attributed to the PDF.
