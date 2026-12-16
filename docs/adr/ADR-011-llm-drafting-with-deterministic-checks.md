# ADR-011: LLM-assisted dispute drafting with deterministic checks

**Status:** Accepted (2026-12-16) by the project owner, who chose "draft with LLM" and the recommended evidence bar. Built and tested with a fake model in tests; run once against the live provider on the seed (see the evidence note). Not production.

## Context

The brief requires drafted representment responses with citations, and a clear statement when evidence is insufficient (FR-12, FR-13). The brief also requires that payment data never reaches an LLM in clear text (Data Protection). The architecture says any external processing needs approval first.

## Options considered

1. **Template drafter only.** No model. Safe and reproducible, but it cannot judge whether evidence addresses the reason code, which is the hard part.
2. **Model writes the whole letter.** Most fluent, but it can invent facts and citations, and every sentence would need checking after the fact.
3. **Model judges and quotes; code writes the letter (chosen).** The model returns a relevance verdict, a gap note and verbatim quotes with evidence labels. Code composes the letter from those quotes. Every quote is checked against the authorised excerpt it cites. Any failed check refuses the draft.

## Decision

Option 3. Provider: OpenAI, through the SDK already pinned in `requirements.txt`. Model: `LLM_MODEL` from the environment or `.env`. The owner approved sending masked excerpts for authorised evidence to this provider.

Boundaries:

- **Input minimisation.** The prompt holds the reason code and the excerpts the caller is authorised to see (from `dispute_evidence`). It holds no card, account, customer name or amount.
- **Leak gate before sending.** The full prompt is checked. A finding blocks the call; nothing is sent.
- **Injection tripwire.** If any authorised excerpt contains instruction-like text, the draft stops before any call. This is a heuristic (`validate.INSTRUCTION_LIKE`), not a guarantee.
- **Strict schema.** Extra keys, bad labels or malformed JSON refuse the answer. A model that tries to add an action fails here.
- **Verbatim quotes.** Each quote must appear in the excerpt it cites, after whitespace normalisation.
- **Coverage.** Accepted claims must cover every evidence type that REQUIRED_EVIDENCE asks for.
- **Leak gate on the answer and the letter.** Same check as the index.
- **Degradation.** Provider errors become `llm_unavailable` with only the error type name. Scoring is unaffected (it never calls the model).
- **Audit.** Every attempt is stored in `dispute_drafts`, including refusals and degraded runs. Refusals are logged with ids and reasons only.
- **Submission is a privileged action.** A representment needs a complete draft and two senior approvers. It is simulated and is withdrawn on reversal.

## Trade-offs and known limits

- **The checks prove quotes and coverage, not argument quality.** A quote can be real and still not support the reason code. The model's relevance verdict is the only guard against that, and it is a model judgment. LLM-as-judge (brief Requirement 2) is not built.
- **Quote-only letters are plain.** The letter contains only fixed text and verbatim quotes, so it reads as evidence, not argument. This is intentional for a first version.
- **Model drift.** Results depend on the provider's model. The model name and the prompt hash are stored with every attempt, so a run can be traced.
- **Data egress.** Excerpts leave the machine. The seed is synthetic, but the design rule still applies: no production data or sensitive documents without a fresh approval.
- **Relevance is the owner's call.** The seed's only complete dispute (DISP-0000024) was judged by the model not to show a duplicate charge. See the evidence note.

## Revisit if

- Real data is to be sent: a new approval, a data-processing review, and a masking review of excerpts are needed first.
- A letter is drafted in a live run and the quote coverage is judged weak: add the LLM-as-judge step.
- The provider changes or is replaced: update the adapter; the checks do not change.
