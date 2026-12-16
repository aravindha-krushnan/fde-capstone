"""Hand-written fraud rules (scoring plan, Phase 3). Version: rules_v1.

Each rule reads one feature from features_v1 and fires (1) when the feature reaches a
threshold, or does not fire (0). A rule that fires contributes its reason code.

Thresholds are learned from the TRAINING split only. The rule is set so that it fires
for at most TRAIN_FIRE_CAP of training transactions: the smallest threshold that
keeps the fire rate within the cap. Validation and test rows never influence a
threshold. The learned thresholds are frozen in database/ml/rules_v1.json with a
SHA-256 sidecar, and `verify_rules` re-derives them from the training split to check.

The rules are features of the model (ADR-004): their 0/1 outputs are added to the
logistic regression, so the final ranking uses one score.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..build import DATABASE_PATH
from .features import FeatureTable, build_feature_table, check_feature_names
from .split import HASH_PATH as SPLIT_HASH_PATH
from .split import SPLIT_PATH, SPLIT_VERSION, verify_split

RULES_VERSION = "rules_v1"
RULES_PATH = SPLIT_PATH.parent / f"{RULES_VERSION}.json"
RULES_HASH_PATH = SPLIT_PATH.parent / f"{RULES_VERSION}.sha256"
TRAIN_FIRE_CAP = 0.05


@dataclass(frozen=True)
class RuleSpec:
    name: str
    feature: str
    reason_code: str
    description: str


RULE_SPECS: tuple[RuleSpec, ...] = (
    RuleSpec(
        name="amount_above_customer_normal",
        feature="amount_vs_customer_median_log",
        reason_code="AMOUNT_ABOVE_CUSTOMER_NORMAL",
        description="Amount is well above this customer's earlier median (log ratio).",
    ),
    RuleSpec(
        name="device_shared_by_many_cards",
        feature="device_cards_prior_24h",
        reason_code="DEVICE_USED_BY_MANY_CARDS",
        description="Device used by many distinct cards in the last 24 hours.",
    ),
    RuleSpec(
        name="ip_shared_by_many_cards",
        feature="ip_cards_prior_24h",
        reason_code="IP_USED_BY_MANY_CARDS",
        description="IP address used by many distinct cards in the last 24 hours.",
    ),
    RuleSpec(
        name="card_repeat_within_hour",
        feature="card_txns_prior_1h",
        reason_code="CARD_REPEAT_WITHIN_HOUR",
        description="Same card used again within one hour of an earlier transaction.",
    ),
)


@dataclass(frozen=True)
class LearnedRule:
    name: str
    feature: str
    threshold: float
    reason_code: str
    train_fire_rate: float


def check_rule_features(specs: Iterable[RuleSpec] = RULE_SPECS) -> None:
    check_feature_names(spec.feature for spec in specs)


def learn_thresholds(
    table: FeatureTable,
    train_ids: set[str],
    specs: Sequence[RuleSpec] = RULE_SPECS,
    cap: float = TRAIN_FIRE_CAP,
) -> list[LearnedRule]:
    """Smallest threshold per rule whose training fire rate is at most `cap`."""
    check_rule_features(specs)
    column = {name: i for i, name in enumerate(table.names)}
    learned: list[LearnedRule] = []
    for spec in specs:
        index = column[spec.feature]
        values = [row[index] for txn_id, row in zip(table.txn_ids, table.rows) if txn_id in train_ids]
        if not values:
            raise ValueError("no training rows to learn thresholds from.")
        chosen = None
        for candidate in sorted(set(values)):
            fired = sum(1 for value in values if value >= candidate)
            if fired / len(values) <= cap:
                chosen = candidate
                break
        if chosen is None:
            raise ValueError(f"rule {spec.name} cannot meet the fire cap on training data.")
        fired = sum(1 for value in values if value >= chosen)
        learned.append(
            LearnedRule(
                name=spec.name,
                feature=spec.feature,
                threshold=float(chosen),
                reason_code=spec.reason_code,
                train_fire_rate=round(fired / len(values), 4),
            )
        )
    return learned


@dataclass(frozen=True)
class RuleResult:
    hits: tuple[int, ...]
    reason_codes: tuple[str, ...]


def apply_rules(table: FeatureTable, rules: Sequence[LearnedRule]) -> dict[str, RuleResult]:
    """0/1 hit per rule and the reason codes of the rules that fired, per transaction."""
    column = {name: i for i, name in enumerate(table.names)}
    results: dict[str, RuleResult] = {}
    for txn_id, row in zip(table.txn_ids, table.rows):
        hits = tuple(1 if row[column[rule.feature]] >= rule.threshold else 0 for rule in rules)
        codes = tuple(rule.reason_code for rule, hit in zip(rules, hits) if hit)
        results[txn_id] = RuleResult(hits=hits, reason_codes=codes)
    return results


def rule_matrix(table: FeatureTable, rules: Sequence[LearnedRule]) -> list[tuple[int, ...]]:
    """Rule hits in table order, ready to join the model's inputs."""
    results = apply_rules(table, rules)
    return [results[txn_id].hits for txn_id in table.txn_ids]


def _train_ids(split_path: Path) -> tuple[set[str], str]:
    document = json.loads(split_path.read_text(encoding="utf-8"))
    train = {txn for txn, s in document["assignments"].items() if s == "train"}
    return train, document["assignments_sha256"]


def _document(rules: Sequence[LearnedRule], split_sha: str) -> dict[str, Any]:
    return {
        "rules_version": RULES_VERSION,
        "features_version": "features_v1",
        "split_version": SPLIT_VERSION,
        "split_assignments_sha256": split_sha,
        "train_fire_cap": TRAIN_FIRE_CAP,
        "rules": [
            {
                "name": rule.name,
                "feature": rule.feature,
                "threshold": rule.threshold,
                "reason_code": rule.reason_code,
                "train_fire_rate": rule.train_fire_rate,
            }
            for rule in rules
        ],
    }


def write_rules(
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
    rules_path: Path = RULES_PATH,
    hash_path: Path = RULES_HASH_PATH,
) -> dict[str, Any]:
    """Learn and freeze rules_v1 from the training split. Refuses to overwrite."""
    if rules_path.exists() or hash_path.exists():
        raise FileExistsError(f"{rules_path.name} already exists. The rules are frozen; create a new version.")
    problems = verify_split(database_path, split_path, SPLIT_HASH_PATH)
    if problems:
        raise ValueError("split does not verify; refusing to learn rules: " + "; ".join(problems))
    train, split_sha = _train_ids(split_path)
    table = build_feature_table(database_path)
    learned = learn_thresholds(table, train)
    document = _document(learned, split_sha)
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    rules_path.write_text(text, encoding="utf-8", newline="\n")
    file_hash = hashlib.sha256(rules_path.read_bytes()).hexdigest()
    hash_path.write_text(f"{file_hash}  {rules_path.name}\n", encoding="utf-8", newline="\n")
    return document


def verify_rules(
    database_path: Path = DATABASE_PATH,
    split_path: Path = SPLIT_PATH,
    rules_path: Path = RULES_PATH,
    hash_path: Path = RULES_HASH_PATH,
) -> list[str]:
    """Problems with the frozen rules; empty means they re-derive exactly from the training split."""
    if not rules_path.exists() or not hash_path.exists():
        return [f"{rules_path.name} or its hash file is missing."]
    problems: list[str] = []
    expected = hash_path.read_text(encoding="utf-8").split()[0]
    if hashlib.sha256(rules_path.read_bytes()).hexdigest() != expected:
        problems.append("rules file hash does not match the recorded SHA-256 (file changed).")

    stored = json.loads(rules_path.read_text(encoding="utf-8"))
    train, split_sha = _train_ids(split_path)
    if stored.get("split_assignments_sha256") != split_sha:
        problems.append("rules were learned from a different split.")

    table = build_feature_table(database_path)
    rederived = _document(learn_thresholds(table, train), split_sha)
    if rederived["rules"] != stored.get("rules"):
        problems.append("stored thresholds do not match thresholds re-derived from the training split.")
    return problems
