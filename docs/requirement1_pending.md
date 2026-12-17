# Requirement 1 (Basic): pending list

Status as of 2026-12-16, branch `requirement1-basic` (last commit `fb25b3c`). Source of the nine items: `docs/rules_v3_plan.md`, section 1.

Status key: **Done** (built, tested, committed), **Partial** (some of the item is done), **Open** (not started).

## Summary

| # | Item | Status | Workstream | What is still pending |
|---|---|---|---|---|
| R1 | Multi-source ingestion, including PDF and image evidence through OCR | Done for the seed; OCR tested on clean images only | W2 | Local OCR works: Tesseract 5.4 installed, `build --ocr tesseract`. 5 of 5 seed PNGs reconcile (similarity 1.0), full build 57 loaded, 0 quarantined (`docs/evidence/w2_local_ocr.md`). LlamaParse stays opt-in, not used. Limit: clean rendered images only; scanned or degraded documents are not tested. Open: re-measure retrieval and drafting on the OCR database (`database/copilot-ocr-tesseract.sqlite3`). |
| R2 | Real-time fraud scoring, rules plus ML, reason codes | Done for the pre-registered scope (ADR-014). Rules empty; model on 15 features | W6 | `rules_v3` has no active rules: no candidate passes the unchanged ADR-007 criteria. Device and IP sharing pass the fire, count and lift criteria (lift 2.6, 2.7) and are excluded only by the duplicate-raw-count rule. `model_v3` fitted on split_v2 (C = 1.0). Validation recall 68.2% at the 25% budget: meets the 60% prototype target (ADR-003), not the brief's 80%. Test split not read. Owner decided: duplicate-count exclusion kept; v3 test split not read. Both are limitations of this release (ADR-014). |
| R3 | Alert correlation into cases; graph of accounts, cards, devices, IPs and merchants | Reconciled (ADR-015, accepted by owner) | W3 | The candidate pool already covered all five entity types (`correlation/policy.py`, 186 candidates), and ADR-008 chose device-only under the pre-registered criteria. Re-running the same pool would reproduce `links_v1`, so no `links_v2` is frozen. Limitation: only device links form cases. |
| R4 | Dispute copilot: classify, assemble evidence, draft cited letters, state insufficient evidence | Partial | W4 | Classifier measured (`docs/evidence/w4_classifier_accuracy.md`): seed 0/50 correct, all 50 abstain; v2 50/50, but v2 is circular (cues written from the seed wording), so it is not an accuracy claim. `REQUIRED_EVIDENCE` approved by the owner. Closed as cannot-do here: an independent labelled set and letters on non-fixture data need real dispute records, which the repository does not contain (R-R4-01, R-R4-03). Two-cited-letter target is met only on v2. |
| R5 | Hybrid search with metadata filters and a fallback | Partial | W5 | Done: keyword fallback when the vector side fails (`degraded: true`), and the golden-set comparison (`docs/evidence/w5_hybrid_vs_keyword.md`). Hybrid equals keyword-only on the golden set (50% mean recall@5 both). Open: the vector side is a stand-in (hashed trigrams, not an embedding model); the owner confirms the stand-in declaration. |
| R6 | Deadline tracking and prioritised work queue | Partial | W8 | Done as a configured rule (`PRIORITY_RULE` in `gold/dispute_queue.py`): tier 0 overdue, 1 in window with no evidence, 2 in window with evidence, 3 later; then due date, then ID. Limit applies after ranking. Tests in `tests/test_gold_dispute_queue.py`. Owner to confirm the rule (amount is not in it) and the 48-hour window (a demo setting). |
| R7 | Data masking and tokenisation, including customer names | Partial | W1 | Done: name masking in the pipeline, measured (190/190 in-scope recall, 28/29 precision on non-names after the NER filter), sink-checked, and live drafting checked (0 names in prompts, responses, or drafts). Detector added (spaCy `en_core_web_sm`): prose names outside the pool 13/20 held-out (was 0/20); precision 28/29 on non-names (optimistic). Residual gap accepted by the owner (R-W1-01). |
| R8 | Tool-calling: transaction lookup, device history, merchant profile, dispute status | Done | — | Added `device_history` (staff only, from `device_events`) and `merchant_profile` (merchant users see only their own merchant, and no fraud-score counts). 10 tests in `tests/test_gateway_profile_tools.py`. The gateway now registers 20 tools. |
| R9 | Memory and session management scoped to a case | Done | — | No gap found. |
| R10 | APIs with validation and idempotency keys; analyst console | Partial | W7 | Done: keys are required on `POST /v1/actions`, `POST /v1/actions/{id}/{approve,reject,execute,reverse}`, `POST /v1/chat`, and the same decisions and `draft_dispute` under `/v1/tools/` (`api/idempotency.py`, 15 tests in `tests/test_idempotency_decisions.py`). Open: the owner should confirm the contract. `reveal_card_data` and `unmask` are not keyed (audit-only, no state change). Known limit: a crash between claim and response leaves the key pending until cleared. |

## Workstream status

| Workstream | Item | Status | Done so far | Next step |
|---|---|---|---|---|
| W1 | R7 names | Phases 1–4 done | Inventory, v4 seed revision, masking rules, measurement, sink scan, live drafting check, risk register (R-W1-01 to 06) | Name detector decision; review of `REQUIRED_EVIDENCE` is W4 |
| W2 | R1 OCR and PDF | Phases 0, 1 and wiring done | pypdf extraction (52/52 PDFs reconcile); LlamaParse for images (5/5 on synthetic PNGs); `extract` mode made default; live DB rebuilt with `--ocr llamaparse` (57 loaded, 0 quarantined) | Confirm policy PDFs; confirm upload guard scope; re-measure retrieval and drafting |
| W3 | R3 correlation | Reconciled (ADR-015, proposed) | Pool already covers all five entity types; device-only policy stands | Owner confirms ADR-015 |
| W4 | R4 copilot | Partial | Classifier measured on seed and v2 (`scripts/measure_classifier.py`, evidence note) | Held-out labelled set; `REQUIRED_EVIDENCE` review |
| W5 | R5 hybrid search | Done (owner confirms stand-in) | Fallback, tests, golden-set comparison, evidence note | Owner confirms stand-in declaration |
| W6 | R2 rules | Done for the pre-registered scope (ADR-014) | ADR-014 written before the run; version-aware scoring (`scoring/versions.py`); `rules_v3` (empty), `model_v3`, batch scores, streaming with active rules, 9 tests in `tests/test_scoring_v3.py`; validation evaluation; test split refused | Owner decides the duplicate-count exclusion and whether the v3 test split may be read |
| W7 | R10 idempotency | Done (owner confirms contract) | Contract in `api/idempotency.py`; keys on decision routes, chat and `draft_dispute` | Owner confirms the contract |
| W8 | R6 deadlines | Done (owner confirms rule) | Tiered `PRIORITY_RULE`, `at_risk_count`, tests | Owner confirms the rule and the 48-hour window |

## Owner decisions still needed

1. Approve the workstream order (W1, W2, W5, W4, W3, W6, W7, W8).
2. W1: approve the name-detection approach, or an interim control for prose names.
3. W2: confirm the cloud parser stays opt-in. Confirm that LlamaParse may be used on real documents only after masking or an agreement.
4. W3: approve ADR-015.
5. W4: review `REQUIRED_EVIDENCE`; confirm the classifier evaluation approach.
6. W5: confirm the keyword fallback and the stand-in declaration.
7. W6: approve ADR-014 and the rules steps.
8. W7: approve the idempotency contract.
9. W8: define the priority rule and confirm the 48-hour window.

## Owner decisions taken (2026-12-16)

- R1: Tesseract installed and used for local OCR. LlamaParse stays opt-in and is not used.
- R2: duplicate-count exclusion kept; v3 test split not read. Both recorded as limitations (ADR-014).
- R3: ADR-015 accepted (device links only; no `links_v2`).
- R4: `REQUIRED_EVIDENCE` approved as written (fraud claims need the complaint alone; known thin, R-R4-02). Held-out classifier check run: 0 of 40 correct, 39 abstained. Not tuned on that set. Recorded as R-R4-01.
- R5: vector index accepted as a stand-in, declared in the release notes.
- R6: priority rule confirmed (amount not included). The 48-hour window kept as a demo setting and labelled as one.
- R7: name gap accepted and recorded in the risk register (R-W1-01). Not closed. Detector added after the decision (spaCy `en_core_web_sm`): held-out prose 13/20 (was 0/20), precision 28/29 on non-names (optimistic).

## Closed on 2026-12-16 as cannot do here

- R2 result (80% recall): cannot do within the pre-registered scope. No rule passes ADR-007; 68.2% validation recall stays as measured. Reaching 80% needs a new pre-registered model and new signal. Recorded as R-R2-03.
- R4 accuracy: cannot do here. No independent labelled dispute set exists in the repository, so no accuracy claim is made. Recorded as R-R4-01.
- R4 letters on non-fixture data: cannot do here. The only dispute corpus is the synthetic fixture. Recorded as R-R4-03.
- R7 names in prose: partly fixed (detector added). The residual gap stays open and accepted. Recorded as R-W1-01.
- R10: idempotency contract approved.
- Release notes: `docs/release-notes.md`. Risk register covers every item: `docs/risk-register.md`.

## Known risks and limits

- The live database was rebuilt in extract mode with LlamaParse, so retrieval and drafting results from before the rebuild no longer describe the live database. They need re-measuring.
- The live build skipped the live event sync because the event generator was not reachable.
- The five PNG documents are sent to LlamaCloud when the build runs with `--ocr llamaparse`. This was approved for synthetic data only.
- The `test_generator_is_deterministic` Windows rename error was seen once and not reproduced. The generator does not retry on rename.
- The risk register (`docs/risk-register.md`) covers W1 only. Other workstreams need entries.
