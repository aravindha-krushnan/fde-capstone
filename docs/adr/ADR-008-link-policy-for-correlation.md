# ADR-008: Link policy for alert correlation

**Status:** Accepted (2026-12-16). The policy was selected on training data and frozen as `database/ml/links_v1.json`. Validation was a check after the choice. The test split was not read.

## Context

Correlation (FR-07, FR-08) groups alerts into cases through shared entities: card, customer, device, merchant and network tokens in `entity_links`. Two entity types are a problem in the seed:

- Networks and devices are shared with ordinary transactions as well as ring members, so linking on them can merge unrelated alerts.
- Cards alone leave most rings unconnected.

Phase 0 baseline (all alerts, card-only links): 31 groups of two or more alerts; only 8 contain a single ring label or none. Maximum transactions per entity: card 5, customer 12, merchant 18, device 43, network 119.

## Options considered

A policy is a set of allowed entity types and one fan-out cap. Candidates: every non-empty set of the five types (31) crossed with caps 2, 5, 12, 18, 43 and 119 (186 in total). The cap ignores any entity linked to more transactions than the cap.

## Decision

Selection criteria, fixed before any candidate was scored:

1. A **pure ring case** has at least two members, every member carries a ring label, and all labels are the same ring. A case with a non-ring member, or with two rings, is **mixed**. A case with no ring member is **non-ring**.
2. A candidate is **eligible** when every ring present in the training split has at least one pure ring case.
3. Among eligible candidates, choose the largest **ring recall**: the share of training ring alerts that sit in pure ring cases.
4. Ties: fewer entity types, then the smaller cap, then the fixed candidate order.
5. If no candidate is eligible, nothing is frozen and the result is reported as a miss.

Data rules:
- Selection uses training alerts and training ring labels only. Validation is reported after the choice. The test split is not read by correlation.
- Fan-out is counted over all rows of `entity_links`. This is link structure, not a label, and it matches how the scoring features count earlier rows. It is noted here because the test rows contribute to the counts, even though no test label or result is used.
- Labels are never inputs to case building (`graph.build_cases`). A test checks that clearing the labels leaves the cases unchanged.

## Results

Training (142 alerts, 3 rings). 14 of 186 candidates are eligible. Chosen: **types = device, fan-out cap = 43**.

| Measure | Training |
|---|---|
| Cases | 10 (pure ring 6, mixed 3, non-ring 1) |
| Largest case | 16 |
| Ring recall in pure ring cases | 69.9% |
| RING-001 | 30 of 42 alerted members in pure cases (recovered) |
| RING-002 | 31 of 43 (recovered) |
| RING-003 | 25 of 38 (recovered) |

Validation check (49 alerts; not used for the choice):

| Measure | Validation |
|---|---|
| Cases | 9 (pure ring 8, mixed 1, non-ring 0) |
| Largest case | 8 |
| Ring recall in pure ring cases | 88.6% |
| RING-001 | 9 of 14 (recovered) |
| RING-002 | 17 of 17 (recovered) |
| RING-003 | 13 of 13 (recovered) |

All three rings are recovered on training and on validation, so the FR-08 check passes on both.

Production correlation (`python -m data_pipeline correlate`) builds cases from all 250 alerts, which includes test-split transactions. It reads no labels, and no metric in this ADR uses the test split. The run produced 14 cases with 231 members, largest 27.

## Trade-offs

- **Benefit:** a single allowed type (device) gives the highest training ring recall among eligible candidates. The cap of 43 excludes no device in the seed, because the largest device has 43 links.
- **Cost:** the device-only policy ignores cards and networks, so a ring member that does not share a device with another alerted member stays out of a case.
- **Limit:** pure cases are strict. One non-ring member makes a case mixed, so recall is a conservative measure. Mixed cases are reported, not hidden.
- **Limit:** the seed's rings are unusually easy to spot and share devices by design. These results describe this data, not real fraud rings.

**Revisit if:** a new scoring run or a new seed changes the alert set or the link structure. A new policy needs a new version (`links_v2`) and a note here; `links_v1` is not changed.
