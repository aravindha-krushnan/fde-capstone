"""Case builder: group alerts into cases through shared, allowed, low-fan-out entities.

Two alerts are linked when they share an entity whose type is allowed by the policy and
whose fan-out (number of linked transactions, all rows) is at or below the cap. A case is
a connected component of linked alerts with at least two members. Singletons are not cases.

Inputs are the alert set, the link table and the policy. Labels are not inputs, so the
cases cannot depend on the ground-truth rings (checked by a test).
"""

import hashlib
from dataclasses import dataclass
from typing import Iterable

from .policy import Policy


@dataclass(frozen=True)
class Case:
    case_id: str
    members: tuple[str, ...]
    shared_entities: tuple[str, ...]


def case_id_for(members: Iterable[str], policy: Policy) -> str:
    """Deterministic ID: the same members under the same policy always give the same ID."""
    material = "|".join([str(policy.cap), ",".join(policy.types), *sorted(members)])
    return "CASE-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16].upper()


def build_cases(
    alerts: Iterable[str],
    policy: Policy,
    entity_txns: dict[str, set[str]],
    entity_types: dict[str, str],
) -> list[Case]:
    alert_set = set(alerts)
    parent = {t: t for t in alert_set}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            # Smaller ID becomes the root, so the result does not depend on set order.
            if rb < ra:
                ra, rb = rb, ra
            parent[rb] = ra

    shared: dict[str, list[str]] = {}
    for entity, txns in entity_txns.items():
        if entity_types.get(entity) not in policy.types:
            continue
        if len(txns) > policy.cap:
            continue
        members = sorted(txns & alert_set)
        if len(members) < 2:
            continue
        for other in members[1:]:
            union(members[0], other)
        shared[entity] = members

    groups: dict[str, list[str]] = {}
    for txn in alert_set:
        groups.setdefault(find(txn), []).append(txn)

    cases: list[Case] = []
    for root, members in groups.items():
        if len(members) < 2:
            continue
        members = sorted(members)
        entities = tuple(sorted(e for e, ms in shared.items() if find(ms[0]) == root))
        cases.append(Case(case_id_for(members, policy), tuple(members), entities))
    return sorted(cases, key=lambda c: c.case_id)
