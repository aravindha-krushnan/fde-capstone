# ADR-015: Link-policy reconciliation (no new policy)

**Status:** Accepted by the project owner (2026-12-16). Records a reconciliation of the pending item R3. It freezes nothing and changes no artifact.

## Context

The pending list (`docs/requirement1_pending.md`, R3) says that alerts link only through device, that the candidate pool covers only one entity type, and that a `links_v2` must be selected over all entity types. The brief asks for accounts, cards, devices, IPs and merchants to be linked into a graph.

Checked against the code and ADR-008 on 2026-12-16:

- `correlation/policy.py` defines `ENTITY_TYPES = (card, customer, device, merchant, network)`. `candidates()` enumerates every non-empty subset of those five types crossed with the fan-out caps `(2, 5, 12, 18, 43, 119)`. That is 186 candidates, and the pool already covers all entity types.
- ADR-008 selected over that pool, on training rows only, under the criteria it recorded before the choice. 14 of 186 candidates were eligible, and the chosen policy was `types = device`, cap 43 (training ring recall in pure ring cases 69.9%). It was frozen as `database/ml/links_v1.json`.
- IPs are not a separate entity type. They enter the graph as `network` tokens (subnet tokens, `IP-SUBNET-TOKEN-*`).

## Options considered

1. **Re-run selection over the same pool with the same criteria, and freeze `links_v2`.** The inputs are unchanged, so the result is the same device-only policy. The new file would duplicate `links_v1`. Rejected as pointless.
2. **Change the criteria so a multi-type policy wins (for example, a higher ring-recall threshold, or counting coverage of all rings).** This loosens or moves criteria after seeing the results, which the project's pre-registration rule forbids. Rejected.
3. **Keep `links_v1`, record the reconciliation here, and show all five entity types in the case view.** Chosen. The selection stays as pre-registered, and the graph still carries every entity type that is stored.

## Decision

- Keep `links_v1` (device links, cap 43) as the policy that forms cases. Do not freeze `links_v2`.
- The brief's "accounts, cards, devices, IPs and merchants in a graph" is met by the stored graph (`entity_links` covers all five types) and by the case view showing shared entities. Cases are formed only through the device link, as ADR-008 chose.
- The pending note's claim that the pool covered one type is wrong and is corrected in `docs/requirement1_pending.md`.

## Consequences and trade-offs

- A ring member that shares a card, customer, merchant or network with ring members, but no device, is not linked into a case. ADR-008 records this cost ("a ring member that does not share a device ... stays out of a case").
- The choice describes the seed. The seed's rings are unusually easy to spot and share devices by design, so the result is not evidence about real rings.
- Validation and test results are unchanged. The test split is not read by correlation.

## What would change this

A new labelled set in which the device-only policy misses rings, with criteria written and committed before the candidate pool is run again. That would be a new ADR and a new policy version, with `links_v1` left in place.
