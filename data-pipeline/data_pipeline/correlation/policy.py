"""Link policy for alert correlation (correlation plan, Phase 1).

A policy names the entity types that may link two alerts, and a fan-out cap. An entity
linked to more transactions than the cap is ignored, because a very common entity (for
example a network shared by many customers) would join unrelated alerts.

Selection (ADR-008): chosen on the TRAINING split only, by criteria fixed before the
choice is made. The validation split is reported as a check, and the test split is not
read. The chosen policy is frozen as database/ml/links_v1.json with a SHA-256 sidecar;
regenerating it is refused. `verify_policy` re-derives the choice from training data.
"""

import hashlib
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any

from ..build import DATABASE_PATH, REPO_ROOT
from ..scoring.split import SPLIT_PATH, verify_split

POLICY_VERSION = "links_v1"
POLICY_DIR = REPO_ROOT / "database" / "ml"
POLICY_PATH = POLICY_DIR / f"{POLICY_VERSION}.json"
POLICY_HASH_PATH = POLICY_DIR / f"{POLICY_VERSION}.sha256"

ENTITY_TYPES = ("card", "customer", "device", "merchant", "network")
# Fan-out caps considered. The largest value is the biggest network in the seed (119 links).
CAP_GRID = (2, 5, 12, 18, 43, 119)


@dataclass(frozen=True, order=True)
class Policy:
    types: tuple[str, ...]
    cap: int

    def describe(self) -> dict[str, Any]:
        return {"types": list(self.types), "fanout_cap": self.cap}


def candidates() -> list[Policy]:
    """Every non-empty set of entity types crossed with every cap, in a fixed order."""
    out: list[Policy] = []
    for size in range(1, len(ENTITY_TYPES) + 1):
        for types in combinations(ENTITY_TYPES, size):
            for cap in CAP_GRID:
                out.append(Policy(types, cap))
    return out


def load_links(database_path: Path = DATABASE_PATH) -> tuple[dict[str, set[str]], dict[str, str]]:
    """Entity -> set of linked transactions, and entity -> entity type. Read-only.

    Fan-out is a property of the link table, not of labels. It counts every linked
    transaction, the same way the scoring features count earlier rows.
    """
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT l.entity_id, l.txn_id, e.entity_type "
            "FROM entity_links l JOIN entities e ON e.entity_id = l.entity_id"
        ).fetchall()
    finally:
        connection.close()
    txns: dict[str, set[str]] = defaultdict(set)
    types: dict[str, str] = {}
    for entity, txn, entity_type in rows:
        txns[entity].add(txn)
        types[entity] = entity_type
    return dict(txns), types


def load_alerts(database_path: Path, rules_version: str, model_version: str) -> set[str]:
    """Transactions flagged alert = 1 by one scoring version. Read-only."""
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT txn_id FROM scores WHERE alert = 1 AND rules_version = ? AND model_version = ?",
            (rules_version, model_version),
        ).fetchall()
    finally:
        connection.close()
    return {row[0] for row in rows}


def load_ring_labels(database_path: Path = DATABASE_PATH) -> dict[str, str]:
    """Ring labels for labelled seed transactions. Used for evaluation only, never for linking."""
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT txn_id, gt_ring_id FROM transactions WHERE gt_ring_id IS NOT NULL"
        ).fetchall()
    finally:
        connection.close()
    return {txn: ring for txn, ring in rows}


def load_split_assignment(split_path: Path = SPLIT_PATH) -> dict[str, str]:
    return json.loads(split_path.read_text(encoding="utf-8"))["assignments"]


def write_policy(document: dict[str, Any], path: Path = POLICY_PATH, hash_path: Path = POLICY_HASH_PATH) -> None:
    """Freeze the policy once. Refuses to overwrite."""
    if path.exists() or hash_path.exists():
        raise FileExistsError(f"{path.name} already exists. The link policy is frozen; create a new version.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    hash_path.write_text(f"{file_hash}  {path.name}\n", encoding="utf-8", newline="\n")


def read_policy(path: Path = POLICY_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_policy(
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
    path: Path = POLICY_PATH,
    hash_path: Path = POLICY_HASH_PATH,
) -> list[str]:
    """Problems with the frozen policy: hash, and the choice re-derived from training data."""
    # Imported here: evaluate.py imports this module, so a top-level import would be circular.
    from .evaluate import select_policy

    problems: list[str] = []
    if not path.exists() or not hash_path.exists():
        return [f"{path.name} or its SHA-256 sidecar is missing."]
    expected = hash_path.read_text(encoding="utf-8").split()[0]
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        problems.append("link policy file hash does not match the recorded SHA-256 (file changed).")
    stored = read_policy(path)
    problems.extend(verify_split(database_path, split_path))
    if problems:
        return problems
    refit = select_policy(database_path, split_path)
    if refit["selected"] != stored["selected"]:
        problems.append("link policy does not re-derive from the training split (selection differs).")
    if refit["split_assignments_sha256"] != stored["split_assignments_sha256"]:
        problems.append("link policy was selected with a different split file.")
    return problems
