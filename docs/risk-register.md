Written for: the project owner and reviewers, as the residual risk register for the copilot prototype (started 2026-12-16). Only the W1 (customer-name masking) entries are complete; the other workstreams have not been entered.

# Residual risk register

Scale: likelihood and impact are Low, Medium or High. Owner is a role, to be named by the project owner.

## W1: customer-name masking

| ID | Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|---|
| R-W1-01 | A customer name outside the synthetic pool appears in running prose and is stored unmasked (silver, index, prompts). Measured: 0 of 20 held-out prose names masked. | Medium | High: personal data reaches storage and the model | Greetings and sign-offs are masked for any name; prose is masked only for pool names. | Add a name detector (spaCy or Presidio) once a model can be installed. Until then, review a sample of complaint text drawn from real data before use. | Project owner |
| R-W1-02 | A real customer's name matches a stoplist word (for example "World", "Agent") and is not masked in a greeting or sign-off. | Low | Medium | Stoplist kept short and listed in `silver/masking.py`. | Review the stoplist before any real data is loaded. | Project owner |
| R-W1-03 | The live drafting path sends a name to the model in a case the scan did not cover. | Low | High | Leak gate on prompts and responses (includes `customer_name`). Live run on 50 disputes: 0 names in prompts, responses or stored drafts. | Repeat the scan on each new seed revision and on real data. Note that canary complaints are not linked to disputes in this seed, so the drafting canary is untested. | Project owner |
| R-W1-04 | The name pool and the generator's names are real people's names by chance, and the synthetic data is treated as real. | Low | Low | Names are generic, marked synthetic in the manifest, and the revision is described as synthetic. | None needed for the prototype; revisit if the data is ever shared. | Project owner |
| R-W1-05 | Frozen splits and models (`split_v1`, `split_v2`, `rules_v2`, `model_v2`, `links_v1`) are bound to seeds that have no names. A pipeline built from the names revision needs new splits or artifacts. | High (certain, by design) | Medium: a naive rebuild breaks the frozen checks | `docs/seed_names_v4.md` records this. Frozen artifacts are not edited. | Any new split or model is pre-registered for the new seed before fitting. | Project owner |
| R-W1-06 | The leak detector flags random hex identifiers as card or phone numbers, so checks fail at random. | Was High (3.8% of random chat keys); now fixed for hex tokens of 16+ characters | Medium: flaky tests and blocked responses | Identifier rule in `silver/masking.py`; tests in `test_opaque_identifiers.py`. | Stated limit: a card number glued only to hex letters is not flagged. | Project owner |

## Notes

- Register entries for the other requirements (fraud rules, correlation, dispute letters, hybrid search, deadlines, idempotency, OCR) are not written yet and must be added before the register is reviewed as complete.
