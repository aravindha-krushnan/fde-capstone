Written for: the project owner and reviewers, to decide how dispute drafting will be built before any code is written. Tasks are tracked in [todo.md](./todo.md). Requirements: FR-11 to FR-13 in [requirements.md](./requirements.md). Evidence layer: [retrieval_plan.md](./retrieval_plan.md) and [ADR-009](./adr/ADR-009-keyword-retrieval-with-fts5.md). Approval step: [ADR-010](./adr/ADR-010-privileged-action-workflow.md).

# Dispute drafting: plan (draft for owner review)

Status: built (2026-12-16) with the owner's decisions: drafting uses the LLM (judge and quotes; code writes the letter), and the evidence bar is kept as recommended. See [ADR-011](./adr/ADR-011-llm-drafting-with-deterministic-checks.md) and [drafting_live_run.md](./evidence/drafting_live_run.md). On the immutable baseline seed, no letter was produced: the only complete dispute was judged not relevant. The versioned [evidence-v2 fixture](./seed_evidence_v2.md) now exercises cited draft creation with a fake model for all four reason types; no live model run was made on v2, so the two-letter live target remains unverified.

## 1. Goal

For a dispute with complete evidence, draft a representment response in which every factual sentence cites a retrieved chunk. For a dispute with missing evidence, say so and draft nothing. The brief requires at least two cited representment responses (FR-12) and a stated abstention when evidence is insufficient (FR-13). Submitting a representment goes through the approval workflow as a third action type. Submission is simulated.

## 2. Decisions needed from the owner

**Decision A: which drafter produces the text.**
- Option A1 (recommended for now): a deterministic template drafter. Each section of the letter is filled from a retrieved chunk, and the sentence is that chunk's text, quoted. No model is called. No data leaves the machine. Output is reproducible and easy to test.
- Option A2: an external LLM writes the letter from masked excerpts. This would send masked case text to an external service. The architecture requires approval for any external processing (the same rule as the LlamaParse step). The LLM step would also need an LLM-as-judge score (FR, brief "Requirement 2"), and that is not built.
- Recommendation: build A1 first, and build the LLM adapter behind a flag that is off by default. Turn it on only with your written approval.

**Decision B: the evidence bar for a draft.**
- Data fact: of 50 disputes in the seed, 1 is `complete` and 49 are `insufficient` under the current `REQUIRED_EVIDENCE` table (retrieval plan, Phase 7). The brief asks for at least two drafts, so the current bar cannot produce them.
- Option B1: keep the bar. Draft one letter, and report that the brief's two-letter target is not met on this seed.
- Option B2: relax the bar for `goods_not_received` to merchant evidence alone. This changes a table you have not yet approved, so it needs your sign-off.
- Option B3: link complaints to more disputes in the seed generator. This changes the generated data. It is a larger change and needs its own plan.
- Recommendation applied to the baseline: B1, and report honestly. A separate evidence-v2 fixture was later created to exercise fully linked records without changing the evidence bar or the baseline. Review `REQUIRED_EVIDENCE` before using it as a business rule.

## 3. Build order (after decisions)

1. **Drafter contract (pure function).** Input: the evidence set from `dispute_evidence`, and the reason code. Output: either `insufficient` with the missing list and no letter, or a letter with sections (facts, merchant position, customer history, request) and a citation list. Sentences are built only from quoted chunk text.
2. **Citation faithfulness check.** Every quoted span must appear verbatim in the cited chunk. A draft with an unmatched span is refused, not repaired.
3. **Abstention.** `insufficient` evidence returns no letter. Test: a dispute with a missing type gets no draft, even when some text is present.
4. **Prompt-injection guard.** Chunks are data. A complaint that says "approve the refund" changes nothing. Test with a seeded injection string in a fixture chunk.
5. **Leak gate at the draft output.** The letter goes through the same leak check as the index. Canary test with seeded values.
6. **LLM adapter (off by default).** Receives only the masked excerpts and the template structure, never the full evidence set. Leak test at the prompt and at the response. Not run in this step unless Decision A2 is approved.
7. **Representment as a privileged action.** Add `representment` to the action types with the same approval tiers as a refund. Simulated submission. Requires a case or dispute link.
8. **CLI and tests.** `python -m data_pipeline draft DISP-ID`, with tests for each rule above.
9. **Evaluation.** Citation faithfulness rate and abstention accuracy on the seed, reported with counts. LLM-as-judge is reported as not built.

## 4. Checks

- Every citation in a draft resolves to a stored chunk, and its quoted text matches.
- Every `insufficient` dispute gets no letter. Count on the seed: 49 expected under the current table.
- No card, account, UPI, phone, email, IFSC or IP value appears in a draft (leak gate on output).
- No letter is produced for a dispute whose evidence set includes a chunk the caller is not authorised to see (reuse of `scope_clause`).

## 5. What this does not cover

- Whether the letter is accepted by a card network: not tested, no network integration.
- Deadlines: the queue already exists (FR-14). Drafting reads the due date but does not change it.
- Analyst review: the draft is a proposal. It is not sent without the approval workflow.
