"""Link-policy selection, case evaluation, and the correlate command (correlation plan, Phases 1, 5, 6).

Pre-stated criteria (ADR-008), fixed before any candidate was scored:
1. A case is a PURE RING CASE when every member carries a ring label and all labels are the
   same ring, with at least two members. A case with a non-ring member, or with two rings,
   is MIXED. A case with no ring member is NON-RING.
2. A candidate is ELIGIBLE when every ring present in the training split has at least one
   pure ring case.
3. Among eligible candidates, choose the one with the largest RING RECALL: the share of
   training ring alerts that sit in pure ring cases.
4. Ties: fewer entity types, then the smaller fan-out cap, then the fixed candidate order.
5. If no candidate is eligible, nothing is frozen and the result is reported as a miss.

The test split is never read here. Validation is a check, reported after the choice.
"""

import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..build import DATABASE_PATH
from ..scoring.model import MODEL_PATH
from ..scoring.rules import RULES_VERSION, verify_rules
from ..scoring.split import SPLIT_PATH, verify_split
from ..scoring.model import verify_model
from .graph import Case, build_cases
from .models import CaseIn
from .policy import (
    POLICY_PATH,
    POLICY_VERSION,
    Policy,
    candidates,
    load_alerts,
    load_links,
    load_ring_labels,
    read_policy,
    verify_policy,
    write_policy,
)
from .store import write_cases

SELECTION_CRITERIA = (
    "Eligible: every training ring has a pure ring case. Choose the largest ring recall "
    "among eligible candidates; ties go to fewer entity types, then the smaller cap."
)


def _split_maps(split_path: Path) -> tuple[dict[str, str], str]:
    document = json.loads(split_path.read_text(encoding="utf-8"))
    return document["assignments"], document["assignments_sha256"]


def _model_version() -> str:
    return json.loads(MODEL_PATH.read_text(encoding="utf-8"))["model_version"]


def policy_from_document(document: dict[str, Any]) -> Policy:
    selected = document["selected"]
    return Policy(tuple(selected["types"]), int(selected["fanout_cap"]))


def score_cases(
    cases: Iterable[Case],
    rings: dict[str, str],
    alerts: Iterable[str],
    ring_names: Sequence[str],
) -> dict[str, Any]:
    """Pure/mixed/non-ring counts and per-ring recovery. Arithmetic only; nothing is written."""
    alerts = list(alerts)
    ring_alerts = Counter(rings[t] for t in alerts if t in rings)
    pure_members: Counter[str] = Counter()
    pure_cases: Counter[str] = Counter()
    pure_total = mixed = non_ring = largest = 0
    case_list = list(cases)
    for case in case_list:
        largest = max(largest, len(case.members))
        labels = [rings.get(t) for t in case.members]
        ring_labels = {label for label in labels if label}
        if not ring_labels:
            non_ring += 1
        elif all(labels) and len(ring_labels) == 1:
            ring = labels[0]
            pure_total += 1
            pure_members[ring] += len(case.members)
            pure_cases[ring] += 1
        else:
            mixed += 1
    per_ring = {
        ring: {
            "alerted_members": ring_alerts[ring],
            "in_pure_case": pure_members[ring],
            "recovered": pure_cases[ring] > 0,
        }
        for ring in ring_names
    }
    total_ring_alerts = sum(ring_alerts[ring] for ring in ring_names)
    ring_recall_pure = round(sum(pure_members[r] for r in ring_names) / total_ring_alerts, 4) if total_ring_alerts else 0.0
    return {
        "cases": len(case_list),
        "pure_ring_cases": pure_total,
        "mixed_cases": mixed,
        "non_ring_cases": non_ring,
        "largest_case": largest,
        "rings": per_ring,
        "ring_recall_pure": ring_recall_pure,
        "eligible": bool(ring_names) and all(per_ring[r]["recovered"] for r in ring_names),
    }


def select_policy(database_path: Path = DATABASE_PATH, split_path: Path = SPLIT_PATH) -> dict[str, Any]:
    """Choose the link policy on the training split only. Writes nothing."""
    problems = verify_split(database_path, split_path)
    if problems:
        raise ValueError("split does not verify; refusing to select: " + "; ".join(problems))
    assignment, assignments_sha = _split_maps(split_path)
    train_alerts = {t for t in load_alerts(database_path, RULES_VERSION, _model_version()) if assignment.get(t) == "train"}
    entity_txns, entity_types = load_links(database_path)
    train_rings = {t: r for t, r in load_ring_labels(database_path).items() if assignment.get(t) == "train"}
    ring_names = sorted(set(train_rings.values()))

    table = []
    for policy in candidates():
        cases = build_cases(train_alerts, policy, entity_txns, entity_types)
        table.append({"policy": policy.describe(), "metrics": score_cases(cases, train_rings, train_alerts, ring_names)})

    eligible = [row for row in table if row["metrics"]["eligible"]]
    selected = None
    if eligible:
        best = max(
            eligible,
            key=lambda row: (
                row["metrics"]["ring_recall_pure"],
                -len(row["policy"]["types"]),
                -row["policy"]["fanout_cap"],
            ),
        )
        selected = best["policy"]
    return {
        "policy_version": POLICY_VERSION,
        "criteria": SELECTION_CRITERIA,
        "train_alerts": len(train_alerts),
        "training_rings": ring_names,
        "candidates_evaluated": len(table),
        "eligible_candidates": len(eligible),
        "selected": selected,
        "selected_metrics": next((row["metrics"] for row in table if row["policy"] == selected), None),
        "split_assignments_sha256": assignments_sha,
        "table": table,
    }


def run_write_policy(database_path: Path = DATABASE_PATH) -> dict[str, Any]:
    """Select on training and freeze links_v1 once. A miss (no eligible candidate) freezes nothing."""
    document = select_policy(database_path)
    if document["selected"] is None:
        raise ValueError("no candidate meets the ADR-008 criteria on the training split; nothing frozen.")
    write_policy(document)
    return document


def _verify_all(database_path: Path) -> list[str]:
    return (
        verify_split(database_path, SPLIT_PATH)
        + verify_rules(database_path)
        + verify_model(database_path)
        + verify_policy(database_path, SPLIT_PATH)
    )


def run_correlate(database_path: Path = DATABASE_PATH) -> dict[str, Any]:
    """Build cases from every alert of the current scoring version and write them. Verifies inputs first."""
    problems = _verify_all(database_path)
    if problems:
        raise ValueError("frozen inputs do not verify; refusing to correlate: " + "; ".join(problems))
    policy_doc = read_policy(POLICY_PATH)
    policy = policy_from_document(policy_doc)
    model_version = _model_version()
    alerts = load_alerts(database_path, RULES_VERSION, model_version)
    entity_txns, entity_types = load_links(database_path)
    cases = build_cases(alerts, policy, entity_txns, entity_types)
    result = write_cases(
        database_path,
        cases,
        policy_version=POLICY_VERSION,
        rules_version=RULES_VERSION,
        model_version=model_version,
    )
    return {"policy": policy.describe(), "alerts": len(alerts), "cases": len(cases), **result}


def evaluate_split(
    which: str,
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
) -> dict[str, Any]:
    """Case metrics for one split. Cases are built from that split's alerts only. Writes nothing."""
    if which == "test":
        raise ValueError(
            "the test split is not read by correlation (decision of 2026-12-16: left alone)."
        )
    if which not in ("train", "validation"):
        raise ValueError(f"unknown split {which!r}")
    problems = _verify_all(database_path)
    if problems:
        raise ValueError("frozen inputs do not verify; refusing to evaluate: " + "; ".join(problems))
    policy = policy_from_document(read_policy(POLICY_PATH))
    assignment, _ = _split_maps(split_path)
    alerts = {t for t in load_alerts(database_path, RULES_VERSION, _model_version()) if assignment.get(t) == which}
    entity_txns, entity_types = load_links(database_path)
    rings = {t: r for t, r in load_ring_labels(database_path).items() if assignment.get(t) == which}
    ring_names = sorted(set(rings.values()))
    cases = build_cases(alerts, policy, entity_txns, entity_types)
    metrics = score_cases(cases, rings, alerts, ring_names)
    return {
        "split": which,
        "policy": policy.describe(),
        "alerts": len(alerts),
        "rings_in_split": ring_names,
        "metrics": metrics,
    }
