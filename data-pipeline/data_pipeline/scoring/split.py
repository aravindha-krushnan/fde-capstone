"""Frozen train / validation / test split for the fraud model (scoring plan, Phase 1).

Rules:
- Split by card: every transaction of one card_token lands in the same set, so a
  card seen in training never appears in the test set.
- Each set keeps about the overall fraud rate (stratified by label, approximately).
- The assignment is deterministic (seeded order, greedy fill) and is written once to
  database/ml/split_v1.json with a SHA-256 sidecar. Regenerating it is refused; a
  changed split needs a new version (split_v2) and a note in docs/ml_decisions.md.

Only seed transactions (rows with ground-truth labels) are split. Live events have
no labels and are never part of the split.
"""

import hashlib
import json
import random
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..build import DATABASE_PATH, REPO_ROOT, SEED_RUN, seed_fingerprint

SPLIT_VERSION = "split_v1"
SPLIT_DIR = REPO_ROOT / "database" / "ml"
SPLIT_PATH = SPLIT_DIR / f"{SPLIT_VERSION}.json"
HASH_PATH = SPLIT_DIR / f"{SPLIT_VERSION}.sha256"

SETS = ("train", "validation", "test")
TARGET_SHARES = {"train": 0.6, "validation": 0.2, "test": 0.2}
SPLIT_SEED = 42
SEARCH_SEEDS = 200
FINGERPRINT_KEY = "seed_fingerprint"


def load_seed_rows(
    database_path: Path = DATABASE_PATH,
    seed_run: Path = SEED_RUN,
) -> list[tuple[str, str, int]]:
    """Return (txn_id, card_token, gt_fraud) for labelled seed transactions, read-only."""
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        stored = connection.execute(
            "SELECT value FROM metadata WHERE key = ?", (FINGERPRINT_KEY,)
        ).fetchone()
        if stored is None or stored[0] != seed_fingerprint(seed_run):
            raise ValueError("Database was not built from the current seed; refusing to split.")
        rows = connection.execute(
            "SELECT txn_id, card_token, gt_fraud FROM transactions "
            "WHERE gt_fraud IS NOT NULL ORDER BY txn_id"
        ).fetchall()
    finally:
        connection.close()
    return [(txn_id, card, int(fraud)) for txn_id, card, fraud in rows]


def _greedy_assign(rows: list[tuple[str, str, int]], seed: int) -> dict[str, str]:
    """One greedy pass. Cards are visited largest first, ties in a seeded random order.

    Each card goes to the set that is furthest below its row target (relative to the
    target), so set sizes end near 60/20/20. Ties go to the set with more fraud still
    needed. The fraud rate is then checked by the caller.
    """
    by_card: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for txn_id, card, fraud in rows:
        by_card[card].append((txn_id, fraud))

    total_rows = len(rows)
    total_fraud = sum(fraud for _, _, fraud in rows)
    overall_rate = total_fraud / total_rows if total_rows else 0.0
    target_rows = {s: TARGET_SHARES[s] * total_rows for s in SETS}
    target_fraud = {s: target_rows[s] * overall_rate for s in SETS}

    cards = sorted(by_card)
    random.Random(seed).shuffle(cards)
    cards.sort(key=lambda card: -len(by_card[card]))

    count_rows = dict.fromkeys(SETS, 0)
    count_fraud = dict.fromkeys(SETS, 0)
    assignment: dict[str, str] = {}

    for card in cards:
        members = by_card[card]
        n = len(members)
        f = sum(fraud for _, fraud in members)
        chosen = max(
            SETS,
            key=lambda s: (
                (target_rows[s] - count_rows[s]) / target_rows[s],
                (target_fraud[s] - count_fraud[s]) / max(target_fraud[s], 1.0),
                -SETS.index(s),  # final tie-break: SETS order, deterministic
            ),
        )
        count_rows[chosen] += n
        count_fraud[chosen] += f
        for txn_id, _ in members:
            assignment[txn_id] = chosen
    return assignment


def _split_error(rows: list[tuple[str, str, int]], assignment: dict[str, str]) -> float:
    """Worst deviation from the target shares and from the overall fraud rate."""
    summary = summarise(rows, assignment)
    total = len(rows)
    overall = sum(fraud for _, _, fraud in rows) / total
    worst = 0.0
    for s in SETS:
        worst = max(worst, abs(summary[s]["rows"] / total - TARGET_SHARES[s]))
        worst = max(worst, abs(summary[s]["fraud_rate"] - overall))
    return worst


def assign_sets(rows: list[tuple[str, str, int]], seed: int = SPLIT_SEED) -> dict[str, str]:
    """Assign every card, and so every transaction, to one set.

    Tries seeds seed, seed+1, ... up to SEARCH_SEEDS and keeps the assignment whose
    worst deviation (share of rows and fraud rate) is smallest. The search is
    deterministic, so the same database always gives the same split.
    """
    best: dict[str, str] | None = None
    best_error = float("inf")
    for offset in range(SEARCH_SEEDS):
        candidate = _greedy_assign(rows, seed + offset)
        error = _split_error(rows, candidate)
        if error < best_error:
            best, best_error = candidate, error
    assert best is not None
    return best


def summarise(rows: list[tuple[str, str, int]], assignment: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Row and fraud counts per set, with the fraud rate."""
    summary = {s: {"rows": 0, "fraud": 0} for s in SETS}
    for txn_id, _, fraud in rows:
        summary[assignment[txn_id]]["rows"] += 1
        summary[assignment[txn_id]]["fraud"] += fraud
    for s in SETS:
        r = summary[s]["rows"]
        summary[s]["fraud_rate"] = round(summary[s]["fraud"] / r, 4) if r else 0.0
    return summary


def assignments_sha256(assignment: dict[str, str]) -> str:
    """Hash of the assignments in canonical form (sorted by txn_id)."""
    canonical = json.dumps(sorted(assignment.items()), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_split_document(
    database_path: Path = DATABASE_PATH,
    seed_run: Path = SEED_RUN,
    split_version: str = SPLIT_VERSION,
) -> dict[str, Any]:
    rows = load_seed_rows(database_path, seed_run)
    assignment = assign_sets(rows)
    return {
        "split_version": split_version,
        "seed_fingerprint": seed_fingerprint(seed_run),
        "split_seed": SPLIT_SEED,
        "method": "card-grouped; largest cards first; greedy fill toward row and fraud targets",
        "target_shares": TARGET_SHARES,
        "summary": summarise(rows, assignment),
        "assignments_sha256": assignments_sha256(assignment),
        "assignments": dict(sorted(assignment.items())),
    }


def write_split(
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
    hash_path: Path = HASH_PATH,
    *,
    seed_run: Path = SEED_RUN,
    split_version: str = SPLIT_VERSION,
) -> dict[str, Any]:
    """Write the frozen split once. Refuses if it already exists."""
    if split_path.exists() or hash_path.exists():
        raise FileExistsError(
            f"{split_path.name} already exists. The split is frozen; create a new version instead."
        )
    document = build_split_document(database_path, seed_run, split_version)
    split_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    split_path.write_text(text, encoding="utf-8", newline="\n")
    file_hash = hashlib.sha256(split_path.read_bytes()).hexdigest()
    hash_path.write_text(f"{file_hash}  {split_path.name}\n", encoding="utf-8", newline="\n")
    return document


def verify_split(
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
    hash_path: Path = HASH_PATH,
    *,
    seed_run: Path = SEED_RUN,
) -> list[str]:
    """Return a list of problems with the frozen split; empty means it checks out."""
    problems: list[str] = []
    if not split_path.exists() or not hash_path.exists():
        return [f"{split_path.name} or its hash file is missing."]

    expected = hash_path.read_text(encoding="utf-8").split()[0]
    actual = hashlib.sha256(split_path.read_bytes()).hexdigest()
    if actual != expected:
        problems.append("split file hash does not match the recorded SHA-256 (file changed).")

    document = json.loads(split_path.read_text(encoding="utf-8"))
    if document.get("seed_fingerprint") != seed_fingerprint(seed_run):
        problems.append("split was made from a different seed.")

    rows = load_seed_rows(database_path, seed_run)
    stored = document["assignments"]
    seed_ids = {txn_id for txn_id, _, _ in rows}
    if set(stored) != seed_ids:
        problems.append("split does not cover exactly the labelled seed transactions.")

    card_of = {txn_id: card for txn_id, card, _ in rows}
    card_sets: dict[str, set[str]] = defaultdict(set)
    for txn_id, s in stored.items():
        if s not in SETS:
            problems.append(f"{txn_id} has unknown set {s!r}.")
        if txn_id in card_of:
            card_sets[card_of[txn_id]].add(s)
    shared = [card for card, sets_ in card_sets.items() if len(sets_) > 1]
    if shared:
        problems.append(f"{len(shared)} card(s) appear in more than one set.")

    if document.get("assignments_sha256") != assignments_sha256(stored):
        problems.append("assignments do not match their recorded SHA-256.")

    if summarise(rows, stored) != document.get("summary"):
        problems.append("stored summary does not match the assignments.")
    return problems
