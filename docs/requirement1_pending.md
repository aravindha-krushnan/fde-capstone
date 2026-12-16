# Requirement 1 (Basic): pending list

Status as of 2026-12-16, branch `requirement1-basic` (last commit `fb25b3c`). Source of the nine items: `docs/rules_v3_plan.md`, section 1.

Status key: **Done** (built, tested, committed), **Partial** (some of the item is done), **Open** (not started).

## Summary

| # | Item | Status | Workstream | What is still pending |
|---|---|---|---|---|
| R1 | Multi-source ingestion, including PDF and image evidence through OCR | Partial | W2 | Policy PDFs confirmed: the seed has 5 `risk_policy` documents, and the live build loaded them in extract mode (57 loaded, 0 quarantined). Open: the upload guard checks stored text, not the image, so real documents need masking or agreement before LlamaParse. Re-measure retrieval and drafting on the new live database. |
| R2 | Real-time fraud scoring, rules plus ML, reason codes | Open | W6 | Write ADR-014 (pre-registration). Build `rules_v3` and `model_v3` on split_v2 under the unchanged ADR-007 criteria. Owner approval first. |
| R3 | Alert correlation into cases; graph of accounts, cards, devices, IPs and merchants | Open | W3 | Write ADR-015. Re-run link-policy selection over all entity types, producing `links_v2`. Owner approval before the candidate pool runs. |
| R4 | Dispute copilot: classify, assemble evidence, draft cited letters, state insufficient evidence | Partial | W4 | Review `REQUIRED_EVIDENCE` with the owner. Measure classifier accuracy. Confirm the two-cited-letter target holds beyond the v2 lexical fixture. |
| R5 | Hybrid search with metadata filters and a fallback | Partial | W5 | Done: keyword fallback when the vector side fails (`degraded: true`), and the golden-set comparison (`docs/evidence/w5_hybrid_vs_keyword.md`). Hybrid equals keyword-only on the golden set (50% mean recall@5 both). Open: the vector side is a stand-in (hashed trigrams, not an embedding model); the owner confirms the stand-in declaration. |
| R6 | Deadline tracking and prioritised work queue | Partial | W8 | Queue orders by due date only. Owner to define the priority rule (due date plus status, amount and evidence completeness). The 48-hour window is a demo setting; the owner must confirm it. |
| R7 | Data masking and tokenisation, including customer names | Partial | W1 | Done: name masking in the pipeline, measured (190/190 in-scope recall, 29/29 precision on non-names), sink-checked, and live drafting checked (0 names in prompts, responses, or drafts). Open: names in running prose outside the known pool (0/20 held-out) need a detector (spaCy or Presidio, not installable here) or an owner decision on interim control. |
| R8 | Tool-calling: transaction lookup, device history, merchant profile, dispute status | Partial | — | Checked: the gateway registers 18 tools (`gateway/gateway.py`, `TOOLS`), not eight. Transaction lookup and dispute status are present. **Device history and merchant profile are not present as tools.** |
| R9 | Memory and session management scoped to a case | Done | — | No gap found. |
| R10 | APIs with validation and idempotency keys; analyst console | Partial | W7 | Done: keys are required on `POST /v1/actions`, `POST /v1/actions/{id}/{approve,reject,execute,reverse}`, `POST /v1/chat`, and the same decisions and `draft_dispute` under `/v1/tools/` (`api/idempotency.py`, 15 tests in `tests/test_idempotency_decisions.py`). Open: the owner should confirm the contract. `reveal_card_data` and `unmask` are not keyed (audit-only, no state change). Known limit: a crash between claim and response leaves the key pending until cleared. |

## Workstream status

| Workstream | Item | Status | Done so far | Next step |
|---|---|---|---|---|
| W1 | R7 names | Phases 1–4 done | Inventory, v4 seed revision, masking rules, measurement, sink scan, live drafting check, risk register (R-W1-01 to 06) | Name detector decision; review of `REQUIRED_EVIDENCE` is W4 |
| W2 | R1 OCR and PDF | Phases 0, 1 and wiring done | pypdf extraction (52/52 PDFs reconcile); LlamaParse for images (5/5 on synthetic PNGs); `extract` mode made default; live DB rebuilt with `--ocr llamaparse` (57 loaded, 0 quarantined) | Confirm policy PDFs; confirm upload guard scope; re-measure retrieval and drafting |
| W3 | R3 correlation | Open | — | ADR-015, then candidate pool and `links_v2` |
| W4 | R4 copilot | Open | — | Review `REQUIRED_EVIDENCE`; classifier accuracy measurement; cited-letter target check |
| W5 | R5 hybrid search | Done (owner confirms stand-in) | Fallback, tests, golden-set comparison, evidence note | Owner confirms stand-in declaration |
| W6 | R2 rules | Open | Plan written in `docs/rules_v3_plan.md` | ADR-014, then `rules_v3` and `model_v3` on split_v2 |
| W7 | R10 idempotency | Done (owner confirms contract) | Contract in `api/idempotency.py`; keys on decision routes, chat and `draft_dispute` | Owner confirms the contract |
| W8 | R6 deadlines | Open | — | Owner defines priority rule |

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

## Known risks and limits

- The live database was rebuilt in extract mode with LlamaParse, so retrieval and drafting results from before the rebuild no longer describe the live database. They need re-measuring.
- The live build skipped the live event sync because the event generator was not reachable.
- The five PNG documents are sent to LlamaCloud when the build runs with `--ocr llamaparse`. This was approved for synthetic data only.
- The `test_generator_is_deterministic` Windows rename error was seen once and not reproduced. The generator does not retry on rename.
- The risk register (`docs/risk-register.md`) covers W1 only. Other workstreams need entries.
