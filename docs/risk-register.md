Written for: the project owner and reviewers, as the residual risk register for the copilot prototype (2026-12-16). It covers every Requirement 1 item: W1 (names), R1 (OCR), R2 (scoring), R3 (correlation), R4 (dispute copilot), R5 (search), R6 (deadlines) and R10 (idempotency).

# Residual risk register

Scale: likelihood and impact are Low, Medium or High. Owner is a role, to be named by the project owner.

## W1: customer-name masking

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-W1-01 | A customer name outside the synthetic pool can still appear in running prose and be stored unmasked (silver, index, prompts). Measured after the spaCy `en_core_web_sm` detector was added: 13 of 20 held-out prose names masked (was 0 of 20); 7 missed, all two-word names the model does not tag in context. Held-out greetings and sign-offs: 20 of 20 each. Precision on 29 non-name texts: 28 of 29 unchanged (0.9655), with one brand false positive ("The Mastercard Network"). Both measures were used to design the filter, so precision is optimistic. | High | High: personal data reaches storage and the model | Pool names, greetings and sign-offs are masked for any name; prose uses the NER detector with a 2–3 word filter. Failing closed when the model cannot load (`NerUnavailable`). | Review a sample of complaint text from real data before use; an independent name set is needed to measure the detector properly. Residual gap accepted by the owner (2026-12-16). | Project owner |
| R-W1-02 | A real customer's name matches a stoplist word (for example "World", "Agent") and is not masked in a greeting or sign-off. | Low | Medium | Stoplist kept short and listed in `silver/masking.py`. | Review the stoplist before any real data is loaded. | Project owner |
| R-W1-03 | The live drafting path sends a name to the model in a case the scan did not cover. | Low | High | Leak gate on prompts and responses (includes `customer_name`). Live run on 50 disputes: 0 names in prompts, responses or stored drafts. | Repeat the scan on each new seed revision and on real data. Note that canary complaints are not linked to disputes in this seed, so the drafting canary is untested. | Project owner |
| R-W1-04 | The name pool and the generator's names are real people's names by chance, and the synthetic data is treated as real. | Low | Low | Names are generic, marked synthetic in the manifest, and the revision is described as synthetic. | None needed for the prototype; revisit if the data is ever shared. | Project owner |
| R-W1-05 | Frozen splits and models (`split_v1`, `split_v2`, `rules_v2`, `model_v2`, `links_v1`) are bound to seeds that have no names. A pipeline built from the names revision needs new splits or artifacts. | High (certain, by design) | Medium: a naive rebuild breaks the frozen checks | `docs/seed_names_v4.md` records this. Frozen artifacts are not edited. | Any new split or model is pre-registered for the new seed before fitting. | Project owner |
| R-W1-06 | The leak detector flags random hex identifiers as card or phone numbers, so checks fail at random. | Was High (3.8% of random chat keys); now fixed for hex tokens of 16+ characters | Medium: flaky tests and blocked responses | Identifier rule in `silver/masking.py`; tests in `test_opaque_identifiers.py`. | Stated limit: a card number glued only to hex letters is not flagged. | Project owner |

## R1: ingestion and OCR

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R1-01 | OCR is tested on five clean, machine-rendered PNGs only (similarity 1.0). Scanned, skewed or low-resolution evidence is untested, so real OCR accuracy is unknown. | High | Medium: missed evidence text in disputes | Reconciliation against expected text quarantines a mismatch; the five images are the only measured set. | Render a scanned-style sample and measure character accuracy before real use. | Project owner |
| R-R1-02 | LlamaParse (cloud OCR) sends document content outside the project if it is enabled on real data. | Low (off by default) | High: personal data leaves the boundary | `--ocr none` is the default; LlamaParse is opt-in and was approved for synthetic data only. | Keep off for real data; add a test that the default build makes no network call. | Project owner |

## R2: fraud scoring

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R2-01 | The duplicate-raw-count exclusion (ADR-007) removes device and IP sharing from the rules, although both carry signal on split_v2 (lift 2.6 and 2.7). The rule layer is therefore empty. | High (certain on this data) | Medium: a rule layer that could explain more alerts is not used | Raw device and IP counts remain model features, so the signal is still used. | Record as a known limit. Any change needs a new pre-registered ADR and a new version. | Project owner |
| R-R2-02 | There is no out-of-sample test result for model_v3 or rules_v3, because the test split was not read. | High (certain) | Medium: the reported result is validation only | Validation reported with the same budget metrics; the refusal is enforced in code (ADR-014). | One-time test read, if the owner later approves it, with a new record. | Project owner |
| R-R2-03 | At the 25% alert budget, validation recall is 68.2%. The brief's production target is 80%. | High (measured) | High: fraud missed at the production target | Meets the 60% prototype target in ADR-003, stated as a prototype target. | CANNOT DO within the pre-registered scope, closed 2026-12-16: no rule passes the unchanged ADR-007 criteria, and reaching 80% would need a new pre-registered model with new signal, which is not in this release. Reported as measured: 68.2% validation recall. | Project owner |

## R3: correlation

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R3-01 | Only device links form cases. A ring member that shares only a card, customer, merchant or network with other members is not linked. | High (by the chosen policy) | Medium: some rings split into several cases | Accepted by the owner in ADR-015 with the cost stated in ADR-008; the case view shows every shared entity that is stored. | Pre-register a new link policy on new labelled data if real rings show this gap. | Project owner |

## R4: dispute copilot

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R4-01 | The reason-code classifier does not recognise paraphrased evidence: 0 of 40 held-out texts were classified, and 39 abstained. Its seed and v2 results are circular. | High (measured) | Medium: the copilot says "insufficient" more often than it should | The classifier abstains rather than guesses (no wrong answers on the held-out set). | CANNOT DO HERE, closed 2026-12-16: an independent labelled set needs real dispute records, and this repository has none. Any set written here is by the same author as the cue words. Until a real set exists, make no accuracy claim. | Project owner |
| R-R4-02 | Fraud disputes require only a complaint as evidence (`REQUIRED_EVIDENCE`), which is thin for a case with no device or transaction evidence. | Medium | Medium: a letter could rest on one customer statement | Approved by the owner as written; the copilot states what is missing. | Add device or transaction evidence to the fraud requirement when such evidence is in the index. | Project owner |
| R-R4-03 | The two cited representment letters are shown only on the v2 revision, which is a lexical fixture. | High | Medium: the drafting result does not show real disputes | Stated in the release notes. Citation check is a verbatim quote test. | CANNOT DO HERE, closed 2026-12-16: the only dispute corpus in the repository is the synthetic fixture, so no cited letter can be produced on non-fixture data. Repeat the drafting run when real or independent dispute records exist. | Project owner |

## R5: hybrid search

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R5-01 | The "vector" side is hashed trigrams, not an embedding model. On the golden set, hybrid equals keyword-only (50% mean recall@5 each). | High (certain) | Low: keyword search gives the same result here | Keyword fallback with `degraded: true`; the stand-in is declared. Accepted by the owner. | Replace with a local embedding model when one can be installed and evaluated. | Project owner |

## R6: deadlines

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R6-01 | The priority rule is a configured business rule, not a validated result. It ignores amount. | Medium | Medium: the wrong disputes may be looked at first | Owner confirmed the rule; the tiers and reasons are shown per item. | Revisit with the owner if amount or network rules should count. | Project owner |
| R-R6-02 | The 48-hour window is a demo setting, not a card-network rule. | Medium | High if used as a real deadline | Confirmed by the owner for the demo, and labelled as a demo setting. | Replace with each network's rule before any live use. | Project owner |

## R7: customer names

Covered by R-W1-01. Names in running prose outside the pool are now detected for most cases (13 of 20 held-out), not all. Owner decision: accept the residual gap and record it here. It is not closed.

## R10: idempotency

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-R10-01 | A crash between claiming an idempotency key and writing the response leaves the key pending until it is cleared by hand. | Low | Medium: a retried action may be blocked until cleared | Owner approved the contract; the limit is stated. | Add an expiry for pending keys with a tested recovery path. | Project owner |

## Notes

- Owner roles are all "Project owner" for this prototype. Name owners before the register is reviewed.
- Requirements 2 items (merchant risk, drift, evaluation framework, LLM judge, feedback loop, dashboard) are out of scope for this release and are not entered here.
