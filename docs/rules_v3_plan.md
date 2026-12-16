Written for: the project owner and reviewers, as the plan for closing every open Requirement 1 (Basic) item in the project brief (2026-12-16).

# Plan: close the open Requirement 1 (Basic) items

Status: **proposed, not started.** No code, data, ADR or commit has changed for this plan. The first step that changes the repository's record (committing a pre-registration ADR) waits for owner approval.

## 1. Scope

The brief's Requirement 1 (Basic) has nine bullets. Their current state, checked against the code and `README.md` on 2026-12-16:

| # | Requirement 1 item | Current state | Gap |
|---|---|---|---|
| R1 | Multi-source ingestion (CSV and JSON transactions; JSON-lines device logs; CSV and XML chargebacks; PDF and image evidence via OCR; text and EML complaints; PDF policies) | Built for all types except OCR and PDF parsing. Evidence and policies load from pre-extracted `document_records.jsonl`. | OCR and PDF parsing are not exercised in the build. |
| R2 | Real-time fraud scoring, rules plus classical ML, reason codes per score | Built for ML. Rules are empty (`rules_v2`). Streaming refuses active rules. | No active rule layer. |
| R3 | Alert correlation into cases; link accounts, cards, devices, IPs and merchants into a graph | Built. The chosen link policy uses device links only (`links_v1`). | Only one entity type links alerts. |
| R4 | Dispute copilot: classify reason codes, assemble evidence, draft cited representments, state insufficient evidence | Built. The original seed yields no letter. The v2 revision yields 25 cited drafts. The classifier exists but has no measured accuracy. | Brief target of two cited letters is met only on the v2 revision, which is a lexical fixture. Classifier accuracy unmeasured. |
| R5 | Hybrid search over cases, disputes and policies with metadata filters | Built as FTS5 keyword search plus a local hashed-trigram vector index. The vector index is a stand-in, not an embedding model. No keyword fallback on vector failure. | Vector side is a stand-in; no fallback. |
| R6 | Deadline tracking with a prioritised work queue | Built for disputes: ordered by due date, with a 48-hour flag. | Prioritisation uses due date only. The 48-hour window is a demo setting. (Smaller gap than first stated.) |
| R7 | Data masking and tokenisation | PAN tokenisation, subnet tokens, and masking of phones, UPI, IFSC, account numbers and IPs are built. Customer names are **not masked**. | Names in complaints and emails are unmasked. |
| R8 | Tool-calling: transaction lookup, device history, merchant profile, dispute status | Gateway has eight tools. Device history and merchant profile are partly covered; confirm in Phase 0. | Confirm coverage of device history and merchant profile. |
| R9 | Memory and session management scoped to a case | Built: case-scoped chat memory, sessions and principals. | None found. |
| R10 | APIs with input validation and idempotency keys; analyst console | Input validation built. Idempotency keys only on `POST /v1/actions` and chat-driven proposals. Console built (case queue, graph, dispute workbench, approval queue, chat). | Idempotency keys not on other write endpoints. |

Items R2, R3, R4, R5 and R7 are the substantive gaps. R1, R6, R8, R9 and R10 are smaller. Each workstream below maps to these items.

## 2. Guiding rules for every workstream

These come from the brief and the project's existing ADRs. They apply to every phase below.

1. **Pre-register before statistics.** Any selection rule, threshold or policy is written and committed (in an ADR) before the statistics that judge it are computed.
2. **Test split stays closed.** The split_v1 test split has been read once (`test_evaluation`). The split_v2 test split has never been read. No workstream reads a test split without owner approval, and every test read is recorded in metadata.
3. **No loosened criteria.** If a candidate fails its criteria, it is reported as failed. Criteria are not changed to produce a pass.
4. **Frozen artifacts stay frozen.** `rules_v2`, `model_v2`, `links_v1`, `split_v1`, `split_v2` and the recorded `test_evaluation` are not edited. New versions are added beside them.
5. **Clear sensitive data never reaches a sink.** Every change that alters text (masking, OCR output, index content) must pass the leakage tests at the prompt, index and log sinks.
6. **Reproducibility.** Each version has a hash, a seed reference and a `--check` command.
7. **Honest reporting.** Results that miss a target are reported as misses. Stubs, simulators and proposals are labelled as such in the release notes.
8. **Full test suite runs in the background** with output to a file. It took 162 s on the last run. The 60-second limit in the user's memory applies to foreground commands.

## 3. Dependencies and order

```
W1 Masking (names)  ──►  re-index (W5)  ──►  retrieval eval  ──►  drafting (W4)
W2 OCR / PDF parse  ──►  re-index (W5)  ──►  retrieval eval
W3 Correlation links ──►  case views / graph (console)
W6 Rules (scoring)   ──►  scores, streaming, evaluation
W7 Idempotency       (independent)
W8 Deadlines         (independent, small)
```

Recommended order: **W1, W2, W5, W4, W3, W6, W7, W8.** Masking goes first because it changes the text that every later step reads. OCR and retrieval follow, then drafting (which depends on retrieval), then correlation and scoring (which read the same entities), then the API and deadline items.

Each workstream is a separate branch with its own ADR, tests and evidence file. Merging to `main` waits for owner review.

---

## W1. Customer-name masking (R7)

**Problem.** `silver/masking.py` masks card numbers, emails, phones, UPI handles, IFSC codes, account numbers after a label, and IPv4 addresses. It does not mask personal names. The `presidio` path needs a spaCy English model, which could not be downloaded in this environment.

**Options considered for the approach**, and why the recommended one is chosen:

- Detect names with an NER model (spaCy or Presidio). Accurate on free text, but the model is not installable here. Not usable without the model.
- Match names against a list. The synthetic generator knows every customer name, so a list can be built from the data. Exact, cheap and testable, but misses names not in the list.
- Pattern rules on structure: greetings ("Dear X"), signatures, EML `From:` and `To:` headers, and sign-off lines. Works on the seed's formats.

**Recommended approach:** a two-part gate. (a) Pseudonymise every name in the known customer list, using the same consistent token per customer across sources. (b) Add structural rules for greetings, sign-offs and EML headers to catch names not in the list. Then measure recall on a labelled set of seeded names.

**Steps.**

1. Inventory: count name-like strings in complaints (text and EML), disputes, evidence and policies. Record the sources and counts.
2. Build the customer name list from the generator's own customer records, not from the seed text, so the list is not derived from the data under test.
3. Add a name tokeniser in `silver/tokenize.py`: consistent pseudonym per customer, keyed like the existing tokens (`COPILOT_TOKEN_KEY`).
4. Add structural rules in `silver/masking.py`: greetings, sign-offs, EML `From`, `To` and `Cc` headers, and "Name: ..." field lines.
5. Seed canary names into test complaints and emails. They must be masked at every sink: silver storage, search index, drafting prompt, drafting response, logs.
6. Measure recall on the seeded canaries and precision on a sample of non-name text. Report both.
7. Optional, if the spaCy model can be installed in a later session: add it as a second detector. Record recall with and without it.
8. Re-run `index` (the gate runs inside the build) and confirm the leak findings are zero.

**Acceptance.**
- Every seeded canary name is absent from silver, the index, prompts, responses and logs (zero leaks in the test set).
- Recall on the canary set and precision on the sample are reported, with counts.
- A residual-risk entry states the names the structural rules cannot catch.
- `tests/test_search_masking.py` extended; a new leakage test covers the name sink.

**Risk.** A structural rule may over-mask legitimate text (for example, a product name after "Dear"). Precision is measured to catch this.

---

## W2. OCR and PDF parsing for evidence and policies (R1)

**Problem.** The brief requires merchant evidence as PDF and images, through OCR, and risk policies as PDF. The build reads pre-extracted text from `document_records.jsonl`. The only parser is `silver/llamaparse.py`, which is a **cloud service**, used on demand. Its use sends document content outside the project.

**Options considered for the approach**, and why the recommended one is chosen:

- Keep LlamaParse. Fast to set up, but it sends content to a third party. Acceptable only for synthetic files, and the brief's privacy rules require that the disclosure be stated. Not the default.
- Local text extraction for PDFs and local OCR for images. No external call. Needs local libraries installed; check availability in Phase 0.
- Keep the pre-extracted text and mark PDF and OCR as not built. Honest, but leaves R1 open.

**Recommended approach:** local PDF text extraction and local OCR, with the extraction reconciled against the existing extracted text. The cloud parser stays off the default path.

**Steps.**

1. Phase 0: check which local PDF and OCR libraries are installed (`pypdf` or `pdfplumber`; `pytesseract` with a Tesseract binary, or `easyocr`). Record what is available. Stop and report if none is available.
2. Inventory the source files: the evidence PDFs and images, and the policy PDFs in the seed. Confirm the count against the manifest (52 evidence, 5 policies in the small profile).
3. Build `silver/extract.py`: local PDF text extraction, and OCR for images and scanned PDFs. Each output carries source file, page and method (`text`, `ocr`).
4. Reconcile: for each file, compare the extracted text with the text in `document_records.jsonl`. Record a similarity score and the failures.
5. Quarantine files that fail extraction. Each quarantined file gets a safe error record (no content echoed).
6. Run the existing masking gate on the extracted text before storage. OCR output is untrusted text (SEC-05): it is never treated as instructions.
7. Render a sample of documents as scanned images to test the OCR path (the brief asks for scanned examples). Record OCR character accuracy on that sample.
8. Keep `llamaparse.py` as an opt-in path. Document that it sends content externally and must be used only on synthetic data.

**Acceptance.**
- Every evidence and policy file in the small profile is extracted by the local path, or quarantined with a reason.
- Reconciliation with the existing extracted text is reported per file, with the failures listed.
- OCR accuracy on the scanned sample is reported with a count.
- The build does not call any external parser by default. A test confirms no network call (sockets patched to fail).
- The brief-scale count (200 evidence files, 20 policies) is marked not built unless the generator profile is run at that size.

**Risk.** Local OCR quality on generated images may be poor; the result is reported as measured, not assumed.

---

## W3. Alert correlation across all entity types (R3)

**Problem.** The brief asks for accounts, cards, devices, IPs and merchants to be linked into a graph. The current policy (`links_v1`, ADR-008) selected `types = device` on training data. `ENTITY_TYPES` already includes `card`, `customer`, `device`, `merchant` and `network`.

**Approach.** Re-run the link-policy selection with a pre-registered candidate pool that includes the other types, using the same ADR-008 criteria. The selection is made on training rows only. The result is frozen as `links_v2`. `links_v1` stays in place.

**Steps.**

1. ADR-015: pre-register the candidate pool (every non-empty combination of the five types, with the fan-out caps already in `policy.py`), the ADR-008 criteria, and the rule that the test split is not read. Commit before any run.
2. Run `evaluate-cases --split train` for every candidate. Record ring recall, purity, largest case and mixed-case count.
3. Freeze the selected policy as `links_v2`, with `verify_policy` and a hash.
4. Report validation as a check, after the choice. Do not change the choice after seeing validation.
5. Add a graph view check: the console shows the entity types used by each case, so an analyst can see why alerts are linked.
6. Check that the wider policy does not merge the ring-free benign alerts into large cases. Report the mixed-case count.

**Acceptance.**
- `links_v2` is frozen, verifies, and is reproducible from ADR-015.
- Ring recall on training and validation is reported for each ring.
- The console shows the link types per case.
- Tests: `tests/test_correlation.py` extended for the new types; leakage test that labels do not affect cases.

**Risk.** Adding `customer` or `card` links may merge unrelated customers who share a common merchant. The fan-out cap and the purity metric are the controls.

---

## W4. Dispute copilot: classification, cited representments, and accuracy (R4)

**Problem.** Three sub-items:

1. The brief's target of two cited representment letters is met only on the v2 revision (25 cited drafts on a live model). The original seed yields one complete dispute, judged not relevant.
2. `REQUIRED_EVIDENCE` in `search/evidence.py` is a proposal pending owner review.
3. The reason classifier (`classify_dispute`) suggests codes from masked evidence. Its accuracy is not measured.

**Approach.** Keep the drafting pipeline as built. Close the three items in order: owner review of the evidence table, a measured classifier, and a documented, reproducible letter run on the v2 revision with the original seed reported as a miss.

**Steps.**

1. Owner review of `REQUIRED_EVIDENCE` (open item in `todo.md`). Record the approved version in an ADR. Until approved, the status stays "proposal" in the release notes.
2. Classifier evaluation: run `classify_dispute` on every dispute in the seed and the v2 revision. The seed's reason codes are the labels. Report accuracy, a confusion table, and the failures by reason code. Use only masked evidence as input.
3. If accuracy is low for a code, report it. Do not tune the classifier on the same labels and report that as a clean result; if tuned, use a held-out subset and state it.
4. Drafting run on v2: run the drafting service on the dispute set with the live model, logged to `dispute_drafts`. Record the number of drafts produced, cited, withheld, and withheld reasons.
5. Citation faithfulness: for each produced letter, check every quote is verbatim in the cited excerpt (existing check) and every citation resolves to an authorised source. Report the rate.
6. LLM-as-judge on letter quality is part of Requirement 2. Keep it out of this workstream and mark it as not built, unless the owner asks for it here.
7. Insufficient evidence: confirm the copilot states "insufficient" for each dispute where a required evidence type is missing. Record the count.
8. Deadlines: link each drafted letter to its dispute's due date (see W8).

**Acceptance.**
- At least two cited representment letters on the v2 revision, from a logged live run, with citation faithfulness reported.
- The original seed result stays in the record as a miss.
- Classifier accuracy and the confusion table are reported on the seed and v2.
- `REQUIRED_EVIDENCE` is either approved (ADR) or marked as a proposal in the release notes.
- Insufficient-evidence states are reported with counts.

**Risk.** The v2 revision is a lexical fixture; letters on it show the pipeline works, not that the drafts are right on real disputes. This is stated in the release notes.

---

## W5. Hybrid search and its fallback (R5)

**Problem.** The "vector" side is a local hashed-trigram index (`search/vectors.py`), not an embedding model. It is a linear scan at query time. There is no fallback when the vector side fails, so a failure is an error. The brief requires hybrid search (keyword plus semantic), and the resilience section requires keyword fallback when the vector index is unavailable.

**Options considered for the approach**, and why the recommended one is chosen:

- Replace the hashed-trigram index with an embedding model run locally. Closer to the brief, but needs a model that is not installed, and it changes the retrieval evaluation. Deferred to Requirement 2 and documented.
- Keep the hashed-trigram index as declared, and add a keyword fallback plus an evaluation that compares hybrid with keyword-only. Cheap, testable, and honest about the stand-in.

**Recommended approach:** keep the current index, declare it as a stand-in (already done), add the keyword fallback, and measure hybrid against keyword-only on the golden set.

**Steps.**

1. Add a fallback in `search/hybrid.py`: if the vector scan raises or the vector table is missing, return keyword-only results and set a `degraded: true` flag in the response.
2. Simulate a vector failure in a test (drop the vector table in a temporary copy). Assert the fallback result equals the keyword-only result.
3. Re-index after any masking change (W1, W2). Confirm the index build is idempotent.
4. Evaluate on the golden set from `search/evaluate.py`: recall at 5 for keyword-only, hybrid, and the existing control. Report with counts.
5. Confirm metadata filters (merchant, reason code, payment method, date) apply to both arms.
6. Record the scan latency (p50 and p95) on the seed. Note that linear scan is a known bottleneck at scale; do not claim scale.
7. Confirm the authorization principal is applied in the vector scan, not only in the keyword path (the same tests as for keyword).

**Acceptance.**
- Fallback test passes; degraded flag shown.
- Hybrid and keyword-only recall reported on the golden set, with the control.
- Filters and authorization tested for both arms.
- Release notes state: the vector index is a stand-in; no embedding model; the fallback is tested in a temporary copy only.

**Risk.** Hybrid may not beat keyword-only on the seed. That result is reported as is.

---

## W6. Rules in fraud scoring (R2)

**Problem.** The active rule set is empty (`rules_v2`, ADR-007). Scoring uses the ML model alone. Streaming refuses active rules.

**Approach.** Build `rules_v3` and `model_v3` on split_v2 using the ADR-007 criteria, unchanged. If no candidate passes, `rules_v3` is empty and the outcome is reported.

**Steps.**
1. Phase 0 (no edits): confirm split_v2 verifies, confirm which database holds the 5,000-row seed, list every hard-coded split_v1 or `rules_v2` / `model_v2` path in `model.py`, `score.py`, `stream.py`, `evaluate.py` and `split.py`, and confirm no code reads the split_v2 test rows.
2. Phase 1: write and commit ADR-014 (context, the four candidates from `RULE_SPECS`, the unchanged ADR-007 criteria including the duplicate-raw-count exclusion, the empty-outcome rule, and what is not allowed) before any `rules_v3` file exists.
3. Phase 2: make `rules.py`, `model.py`, `score.py` and `evaluate.py` version-aware by parameter. Keep `rules_v2` as the default so the frozen file still verifies. Replace the streaming refusal with `apply_rules` on the frozen active rules; keep the refusal when verification fails.
4. Phase 3: run `select_rules` on split_v2 training rows only. Write `rules_v3.json` and its hash with `write_rules`. Run `verify_rules`.
5. Phase 4: fit `model_v3` on training rows (15 features plus active rule hits). Choose C on validation log loss only, from the existing grid. Write `model_v3.json` and its hash; `--check` must pass.
6. Phase 5: score the split_v2 seed. Every row has at least one reason code. Hand-check at least five rows. Replay writes nothing new. Streaming and batch agree on rule hits.
7. Phase 6: validation-only evaluation, reported beside `model_v2` on the same rows. No test-split run without owner approval.
8. Phase 7: tests for rule firing, selection criteria, leakage, verification failures, stream-versus-batch agreement, idempotency, version separation, and the socket-blocked independence check.
9. Phase 8: update ADR-007 (superseded in part), ADR-004, the scoring docs and the README rule status to match the outcome.

**Acceptance.** `rules_v3.json` and `model_v3.json` verify with `--check`; the outcome (rules active or empty) is reported; validation metrics for v2 and v3 are reported on the same rows; the existing tests still pass; no frozen artifact changes.

---

## W7. Idempotency keys across write APIs (R10)

**Problem.** `POST /v1/actions` requires an `Idempotency-Key` header, and chat-driven proposals carry keys. Other write endpoints do not check for a key, so a retried request could create duplicate writes (for example, duplicate memory rows, duplicate ingest events).

**Steps.**

1. Phase 0: list every route in `api/app.py` and classify each as read, or write. For each write, record what it changes.
2. Define one idempotency contract for all writes: a required `Idempotency-Key` (8 to 64 characters, the existing pattern), a stored key table with the request hash and the stored response, and a 422 for a key reused with a different body.
3. Apply the contract to every write route found in step 1. Routes that create memory rows or events get the same contract.
4. Add a table `idempotency_keys` (key, route, request hash, response, created_at). The unique key is (route, key).
5. Tests per write route: same key and body returns the stored response with no new row; same key and different body is refused; missing key is refused; a replay after a restart returns the stored response.
6. Concurrency test: two identical requests at the same time produce one write.

**Acceptance.** Every write route has the contract, and each has a replay test and a conflict test. The replay-after-restart test passes.

**Risk.** Storing the response could store sensitive content. The stored response is checked by the leak gate before it is written.

---

## W8. Deadline tracking and prioritisation (R6)

**Problem.** The dispute queue orders by due date and flags items within 48 hours. The 48-hour window is a demo setting (`DEFAULT_WINDOW_HOURS = 48.0`), not a card-network rule. Priority does not consider status, amount or evidence completeness.

**Approach.** Keep the due-date queue as the base. Add an explicit, documented priority rule that combines due date with evidence status and amount, as a configured policy, not a fitted model. The rule is documented as a business setting for the owner to confirm.

**Steps.**

1. Owner decision: confirm the priority rule (for example, overdue first, then due within the window with missing evidence, then the rest by amount). Record it in an ADR.
2. Implement the rule in `gold/dispute_queue.py`. The queue output shows the reason for each position.
3. Add a "deadlines at risk" count for the 48-hour window, from the same queue, for the console and the API.
4. Tests: ordering by each rule; window boundary; overdue items are not hidden; configuration changes the output as expected.
5. Confirm the copilot's deadline answer and the queue agree on the same as-of date.

**Acceptance.** Priority rule documented and approved; queue reasons shown; tests pass; the copilot and the queue give the same at-risk count.

**Risk.** The priority rule is a business choice, not a measured result. It is stated as configured, not validated.

---

## 4. Cross-cutting deliverables

These are required by the brief's Documentation and Evidence section and must be updated after the workstreams:

1. `README.md`: status for each R item, with the exact commands.
2. `docs/architecture.md`: prototype architecture; where clear data exists; trust boundaries (including the cloud parser if used).
3. `docs/adr/`: ADR-014 (rules), ADR-015 (link policy), plus ADRs for W1 (name masking), W2 (local OCR), W5 (hybrid fallback), W7 (idempotency), W8 (priority rule).
4. `docs/scope-matrix.md`: each R item marked built, partial, stubbed or design-only.
5. `docs/release-notes.md`: what changed, how to verify, known issues, test evidence.
6. `docs/risk-register.md`: residual risks, including names not caught by structural rules, the stand-in vector index, the v2 fixture, the cloud parser, and the split_v1 test read.
7. `docs/evidence/`: one file per workstream with the commands, counts and failures.

## 5. Verification checklist (Requirement 1 complete)

- [ ] R1: local PDF and OCR extraction run on the small profile; reconciliation and OCR accuracy reported; no external parser on the default path.
- [ ] R2: `rules_v3` and `model_v3` verify; outcome reported (rules active or empty).
- [ ] R3: `links_v2` frozen; ring recall reported; console shows link types.
- [ ] R4: two cited letters from a logged live run on v2; citation faithfulness reported; classifier accuracy reported; `REQUIRED_EVIDENCE` approved or marked as a proposal.
- [ ] R5: keyword fallback tested; hybrid vs keyword recall reported; vector index declared as a stand-in.
- [ ] R6: priority rule approved and implemented; at-risk count consistent across queue and copilot.
- [ ] R7: customer names masked with measured recall; zero leaks at all sinks in the test set.
- [ ] R8: device history and merchant profile tools confirmed or added.
- [ ] R9: case-scoped memory tested (already built; confirm tests pass).
- [ ] R10: every write route has the idempotency contract with replay and conflict tests.
- [ ] Full test suite passes; count recorded; run in the background.
- [ ] No frozen artifact changed: `rules_v2`, `model_v2`, `links_v1`, `split_v1`, `split_v2` test split, `test_evaluation`.
- [ ] Every item marked as built, partial, stubbed or design-only in the scope matrix, with no claim beyond the evidence.

## 6. Risks across the plan

| Risk | Mitigation |
|---|---|
| Name masking misses names not in the list or over-masks text | Canary test; precision and recall reported; residual-risk entry. |
| Local OCR not installed or poor quality | Phase 0 check; report measured accuracy; stop and report if no local OCR is available. |
| Cloud parser used on non-synthetic data | Off by default; a test confirms no network call on the default path. |
| Wider link policy merges unrelated cases | Fan-out cap; purity and mixed-case metrics reported. |
| Rules and links selected on too few rows | Criteria checked before selection; empty outcome reported, not loosened. |
| v2 letters are a fixture, not real disputes | Stated in the release notes; the seed result stays in the record. |
| Hybrid does not beat keyword-only | Reported as measured. |
| Idempotency storage holds sensitive content | Stored responses pass the leak gate. |
| Priority rule is a business choice | Owner approval recorded; stated as configured, not validated. |
| Test-split reads accumulate | Every read is recorded; v3 and correlation test reads need owner approval. |

## 7. Out of scope for this plan

Requirement 2 items: multi-agent orchestration, agent-to-agent messages, merchant risk anomaly detection, model drift monitoring, DeepEval-style evaluation, LLM-as-judge for letters, feedback loop, and the operations dashboard. Also out of scope: the brief-scale dataset (200 evidence files, 60,000 transactions), the 10,000 TPS load test, failure and recovery drills, and the CI/CD gates. Those belong to the brief's other sections and need their own plan.

## 8. Decisions needed from the owner

1. Approve the overall order (W1, W2, W5, W4, W3, W6, W7, W8).
2. W1: approve the structural name rules and the customer-list approach.
3. W2: confirm local OCR and PDF libraries may be installed; confirm the cloud parser stays opt-in.
4. W3: approve ADR-015 before the candidate pool is run.
5. W4: review `REQUIRED_EVIDENCE` and confirm the classifier evaluation approach.
6. W5: confirm the keyword fallback and the stand-in declaration.
7. W6: approve the rules steps in W6 above (split_v2, unchanged criteria, ADR-014 first).
8. W7: approve the idempotency contract.
9. W8: define the priority rule.

Nothing starts until the owner approves at least the order in item 1. The first commit that changes the record is ADR-014 for W6, or ADR-015 for W3, whichever is approved first.
