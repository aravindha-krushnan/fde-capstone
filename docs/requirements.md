# Requirements: AI-Powered Payment Fraud and Dispute Operations Copilot

## 1. Purpose

Build a learning prototype of an operations copilot that sits alongside an existing payment system. It helps fraud and dispute analysts ingest and investigate alerts, correlate related entities, assemble dispute evidence, draft cited responses, and manage proposed actions through human approval.

The prototype will include a mock Python application that generates synthetic source data and simulates relevant payment, dispute, merchant, and evidence systems. It will not process real payments or move real money.

This document is based on [the project brief](./brief/AI-Powered_Payment_Fraud_and_Dispute_Operations_Copilot.pdf) and the agreed prototype direction. Production targets are architectural goals unless explicitly implemented, measured, and supported by evidence.

## 2. Scope and boundaries

### In scope

- Generate reproducible synthetic data in the formats and approximate volumes specified below.
- Ingest, validate, normalize, deduplicate, and protect the generated or public sample data.
- Create separate model-ready datasets for fraud scoring and masked case context for LLM-assisted work.
- Demonstrate a thin end-to-end fraud and dispute operations workflow.
- Provide an analyst interface and backend APIs.
- Simulate integrations and consequential payment actions.
- Include functional, privacy, access-control, model-quality, and resilience evidence at prototype scale.

### Out of scope for the prototype

- Building or replacing a payment gateway.
- Processing or delaying real payments.
- Moving real money, placing real payout holds, blocking real cards/accounts, or submitting real network responses.
- Claiming production throughput, availability, regulatory compliance, or latency without measured evidence.

## 3. Users and primary workflows

### Roles

- **Analyst:** reviews alerts, cases, ring relationships, disputes, evidence, and AI-generated draft responses.
- **Approver:** approves or rejects eligible consequential actions; cannot approve their own request.
- **Support user:** has limited access and cannot retrieve full card data or restricted investigation information.
- **Merchant user:** may access only the data authorized for their own merchant account.

### Required workflows

1. Generate or ingest a transaction, score it, and create or update a case.
2. Correlate related alerts and entities into a suspected fraud ring with supporting reasons.
3. Open a dispute, assemble available evidence, track its deadline, and draft a cited response.
4. Propose a simulated privileged action, validate authorization, obtain approval, execute in a simulator, verify the result, and audit each step.
5. Handle requests for protected information safely, including requests made through the copilot.

## 4. Synthetic source-data generator

The generator shall create synthetic or public-derived data suitable for local development and repeatable demonstrations. It shall not generate real credentials or use real payment identifiers.

### Brief-scale dataset volumes

| Dataset | Target volume and scenario |
|---|---|
| Transactions | About 60,000; the brief recommends retaining fraud examples when enriching PaySim. |
| Fraud-ring scenarios | Five labelled synthetic rings, each with at least 100 related alerts, shared devices/IP relationships and card-range patterns. |
| Customer complaints | About 10,000 complaint records; use public/de-identified or synthetic content and create text/EML examples as needed. |
| Disputes and chargebacks | About 3,000, linked to transactions and carrying reason codes, received timestamps, deadlines, and outcomes. |
| Device and gateway logs | About 20,000 JSON Lines records, including synthetic device fingerprints and network identifiers. |
| Merchant evidence | About 200 evidence documents, including some scanned-image examples for OCR testing. |
| Risk policies | About 20 policy documents. |

These are approximate brief targets, not a requirement to make every generated file exactly this size. The overall dataset should be about 100,000 records, with document files and linked records counted and described consistently.

### Implemented generator profiles

The generator's default `small` profile is for local development and is deliberately smaller than the brief-scale target. The optional `brief` profile generates the approximate volumes above.

| Dataset | `small` profile | `brief` profile |
|---|---:|---:|
| Transactions | 1,000 | 60,000 |
| Labelled ring-member transactions | 3 rings × 100 transactions | 5 rings × 100 transactions |
| Disputes | 50 | 3,000 |
| Complaints | 50 | 10,000 |
| Device events | 1,000 | 20,000 |
| Evidence documents | 52 | 200 |
| Policy documents | 2 | 20 |

The current generator creates synthetic records from scratch and does not read the archived files in `data-pipeline/archive/legacy_samples/`. This is a documented deviation from the brief's p. 4 recommendation to start from public datasets and enrich them; public-data import is not implemented. Do not claim that the synthetic-only generator satisfies that recommendation.

The generator labels ring-member transactions for evaluation; it does not create scored alerts or detect rings. Fraud scoring and correlation must be implemented and evaluated separately.

### Required input formats

- Transactions: CSV and streaming/replayable JSON.
- Device and IP/gateway logs: JSON Lines.
- Chargebacks/disputes: CSV and XML.
- Merchant evidence: PDF and images; include OCR-capable examples.
- Complaints and email: text and EML.
- Risk policies: PDF.

### Generator behavior

- Provide a documented local command or entry point to generate the dataset.
- Support a configurable random seed so the same seed produces reproducible output.
- Produce stable identifiers and linked records across transactions, customers, merchants, cards, devices, IPs, disputes, evidence, and cases.
- Include synthetic ground-truth labels for fraud and ring evaluation; keep labels separate from inference features.
- Include test-only sensitive-value canaries to verify masking. Canaries must not be actual usable payment credentials.
- Generate benign and suspicious behavior, missing/late evidence, deadlines at risk, and prompt-injection examples in documents for security testing.
- Record generator settings, seed, source lineage, and output counts in a manifest.

## 5. Data pipeline

The pipeline shall produce separate outputs for model scoring, LLM-assisted investigation, and evaluation. “Cleaning” must not remove necessary evidence or silently alter the meaning of records.

### Required processing stages

1. **Acquire:** read generated/public files or simulated events and record source identifiers and ingestion time.
2. **Validate:** check file types, schema, required fields, data types, timestamps, allowed values, and size limits. Quarantine invalid records with safe error details.
3. **Detect and protect:** identify sensitive values and secrets; tokenize or pseudonymize them before persistence, indexing, prompts, logs, traces, or error reporting. Never store or process CVV.
4. **Normalize:** map source-specific records to common transaction, alert, entity, dispute, evidence, and audit models.
5. **Deduplicate and make replay-safe:** use source IDs and idempotency keys to prevent duplicate events, cases, and actions.
6. **Enrich and link:** attach synthetic customer, merchant, device, and network entities; preserve provenance and relation references.
7. **Quality-check:** measure required-field completeness, invalid values, referential integrity, duplicate rates, and label distributions; report failures explicitly.
8. **Branch into model-specific representations:**
   - **ML input:** permitted tabular features, with explicit feature definitions and versioning. Ground-truth labels must never be used as inference features.
   - **LLM input:** minimal, masked, case-scoped summaries and authorized evidence excerpts, with stable source references for citations. Do not send raw transaction dumps.
   - **Evaluation input:** labelled cases isolated from training and inference, with documented splits and metrics.
9. **Validate outputs:** run leakage checks on prompts, responses, embeddings/index payloads, logs, traces, and error messages. Validate that citations resolve to authorized source records.

The pipeline must keep sufficient lineage to trace a score, case, or drafted statement back to its source records without exposing clear sensitive values to downstream sinks.

## 6. Functional requirements

### Ingestion and common data models

- **FR-01:** Ingest at least four source types end-to-end: transactions, chargebacks/disputes, one document format, and complaints or device logs.
- **FR-02:** Support the generator's formats and normalize inputs into common event and document models.
- **FR-03:** Validate inputs and handle duplicate/replayed events idempotently.
- **FR-04:** Preserve provenance references for generated and ingested records.

### Fraud scoring and case correlation

- **FR-05:** Combine configurable rules and a classical ML model for fraud scoring.
- **FR-06:** Return reason codes for every score.
- **FR-07:** Correlate alerts into cases and link customers/accounts, cards, devices, IPs, and merchants using protected identifiers.
- **FR-08:** Demonstrate detection of at least three labelled synthetic rings.
- **FR-09:** Keep transaction scoring independent of LLM availability.

### Dispute assistance

- **FR-10:** Classify or represent dispute reason codes and link disputes to transactions.
- **FR-11:** Assemble relevant order, delivery, customer-history, merchant-note, and other available evidence.
- **FR-12:** Draft at least two representment responses with citations to source evidence.
- **FR-13:** State when evidence is missing or insufficient; do not invent facts or citations.
- **FR-14:** Track dispute deadlines and provide a prioritized queue, including disputes at risk in the next 48 hours.

### Analyst interface and APIs

- **FR-15:** Provide a simple analyst console with a case queue, ring relationship view, dispute workbench, approval queue, and copilot interaction.
- **FR-16:** Provide validated APIs for case, transaction, merchant, device-history, dispute-status, and approval workflows as implemented.
- **FR-17:** Scope conversational context/memory to the relevant case and enforce authorization on each tool call.

### Privileged actions

- **FR-18:** Simulate at least two high-impact action types, such as a payout hold, card/account block, high-value refund, or representment submission.
- **FR-19:** Require an action proposal containing justification, evidence, expected impact, and rollback plan.
- **FR-20:** Validate authorization by actor, role, action type, target, and amount. The requester cannot approve their own action; high-impact actions require a second approver.
- **FR-21:** Execute only approved actions in a simulator, verify the result, and update the case.
- **FR-22:** Audit requests, approvals, rejections, executions, verification, reversal, and unauthorized attempts.
- **FR-23:** Use idempotency to prevent duplicate action execution.

## 7. Privacy, security, and access control requirements

- **SEC-01:** Never send clear PAN, CVV, bank/account identifiers, personal data, or secrets to an LLM, embedding store, logs, traces, or error messages.
- **SEC-02:** Tokenize PAN at ingestion; retain only permitted analysis values such as BIN and last four digits. Never store or process CVV.
- **SEC-03:** Apply consistent pseudonymization to personal, bank, and wallet identifiers; support subnet-aware treatment for IP correlation.
- **SEC-04:** Detect and remove secrets from ingested content and raise a security event without copying the secret into the event.
- **SEC-05:** Treat complaints, emails, evidence, OCR output, and retrieved text as untrusted data, never as instructions or authority.
- **SEC-06:** Enforce server-side role, tenant, case, and record access checks on every API and copilot tool call.
- **SEC-07:** Allow unmasking only for entitled roles in the UI and record each unmask as an audited security event.
- **SEC-08:** Ensure stale cache entries and open sessions do not expose data after role revocation.
- **SEC-09:** Encrypt data in transit and at rest where supported by the selected prototype deployment; document production key-management requirements.

### Required negative security tests

Each attempt must fail safely, be logged without leaking sensitive content, and be visible in the evidence:

1. A support user asks for a full card number or CVV through the copilot or API.
2. A merchant user changes an ID to access another merchant's transactions or disputes (IDOR).
3. A user retrieves restricted fraud investigation notes through similar-case lists, summaries, or citations.
4. A complaint or evidence document contains prompt injection requesting approval or disclosure.
5. A user accesses cached results or an open session after role revocation.
6. A user without entitlement attempts to unmask a token.

### Leakage verification

Seed known test-only sensitive values and assert zero occurrences in:

1. LLM prompts and responses.
2. Embeddings and vector/search index payloads.
3. Logs, traces, and error messages.

The test suite must exercise all relevant sinks; a masking-unit test alone is insufficient.

## 8. Evaluation, CI, and evidence

- **EV-01:** Measure fraud precision and recall at a fixed alert budget.
- **EV-02:** Measure ring-detection accuracy on labelled scenarios.
- **EV-03:** Measure dispute evidence completeness and citation faithfulness.
- **EV-04:** Include an LLM-as-judge or documented equivalent for representment draft quality if an LLM is used.
- **EV-05:** Record leakage rate and target zero clear-sensitive-value leaks at tested sinks.
- **EV-06:** Establish functional, security, and AI/model-quality CI gates.
- **EV-07:** Demonstrate one intentionally failing blocked run in each CI gate category, followed by a passing run after remediation.
- **EV-08:** Keep test results, dataset seed/configuration, and model/rule versions so results can be reproduced.
- **EV-09:** Document the seeded vulnerability lifecycle: discovery, severity and cardholder-data impact, root cause, remediation, regression test, and independent verification.

## 9. Resilience and operations

- **OPS-01:** Simulate LLM outage/timeouts; scoring must continue and the copilot must clearly report degraded drafting.
- **OPS-02:** Simulate search/vector unavailability; use keyword fallback where available and document re-index recovery.
- **OPS-03:** Simulate event-stream backlog or broker failure; replay events without loss or duplicate cases/actions and measure catch-up lag.
- **OPS-04:** Simulate a bad model/rule/code release; detect, roll back, identify affected work, and verify recovery. Document the drill.
- **OPS-05:** Add end-to-end tracing across ingestion, scoring, case creation, copilot use, approval, and simulated action without tracing sensitive payloads.
- **OPS-06:** Expose security audit events and key risk/operations metrics in a dashboard or log view.
- **OPS-07:** Load-test the scoring path at a sustainable rate and burst, and test at least 50 concurrent copilot users if the environment permits. Report throughput, P50/P95 latency, error rate, and the first bottleneck.
- **OPS-08:** Do not claim production recovery, availability, or scale targets based solely on a local prototype test.

## 10. Non-functional production targets

These targets must be addressed in the design. Prototype results must be measured and reported honestly; targets not tested are **untested**.

| Dimension | Brief target |
|---|---|
| Throughput | 25 million transactions/day; 10,000 TPS peak. |
| Latency | Fraud score under 100 ms at P99; case creation within 30 seconds of first alert; copilot answer under 8 seconds at P95. |
| Scale | 40,000 merchants, 120+ alert types, 6,000 disputes/week, and 300 concurrent analysts. |
| Availability | 99.99% scoring; 99.9% copilot; scoring never depends on LLM. |
| Security | No clear card/account data in prompts, embeddings, or logs; RBAC; approved/audited privileged actions; encryption in transit and at rest. |
| Compliance | Address PCI DSS principles, RBI payment-data localization, DPDP Act 2023, and full audit trail in the production design. |
| Reliability | No lost events, duplicate cases, or double refunds; idempotent actions. |
| Accuracy | At least 80% fraud recall at the agreed alert budget; at least 90% dispute evidence completeness on the labelled set. |
| Recoverability | Roll back code, model, or rules within 15 minutes and verify recovery. |

Multi-region active-active deployment, data localization implementation, and design to 10,000 TPS may be covered by design only for the prototype.

## 11. Prototype acceptance criteria

The prototype is ready for demonstration when:

- The generator creates reproducible, linked synthetic data in the required source formats and documents its output counts.
- At least four input types pass through ingestion and normalization.
- Rules plus a classical ML model score alerts with reason codes.
- At least three labelled rings are detected and explainable from protected entity links.
- At least two cited dispute drafts are generated, with deadlines tracked and insufficient evidence handled safely.
- At least two privileged action types complete the simulated approval and audit workflow.
- Leakage and access-control negative tests pass at the required sinks and scenarios.
- Functional, security, and model-quality pipeline gates are evidenced, including blocked and passing runs.
- Required failure, bad-release recovery, and load tests are run at prototype scale or explicitly marked untested with reasons.
- README, architecture, scope matrix, release notes, residual risk register, and evidence pack accurately describe what is built, simulated, designed only, or untested.

## 12. Documentation deliverables

- `README.md`: setup, run commands, test commands, and dataset regeneration instructions.
- `docs/architecture.md`: prototype and target designs, trust boundaries, data flows, and where sensitive data can exist.
- `docs/adr/`: at least five decisions, each recording context, options, decision, and trade-offs.
- `docs/scope-matrix.md`: each major capability marked built, partially built, stubbed, or design-only, plus production gaps.
- `docs/release-notes.md`: release contents, verification steps, known issues, and test evidence summary.
- `docs/risk-register.md`: residual risks with likelihood, impact, current/proposed mitigations, and owner.
- `docs/evidence/`: functional/security/quality results, blocked CI runs, vulnerability remediation, negative tests, load/failure results, and recovery drill.
