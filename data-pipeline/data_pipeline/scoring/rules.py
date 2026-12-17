"""Hand-written fraud rules (scoring plan, Phase 3). Version: rules_v2.

Rules are OPTIONAL model features (ADR-004). A rule is kept only if it passes the
selection criteria in ADR-007, applied to TRAINING rows only:

1. Fire rate on training rows is at most TRAIN_FIRE_CAP (5%). The threshold is the
   smallest value that meets the cap.
2. The rule fires on at least MIN_FIRED_TRAIN training rows.
3. Among training rows where it fires, the fraud rate is at least MIN_LIFT times the
   training base rate (2x, so at least 60% when the base rate is 30%).
4. The rule's feature is not one of the raw counts already kept in the model
   (DUPLICATE_RAW_FEATURES). Those counts carry the same information with more detail.

rules_v2 has no active rules: no candidate passed the criteria (see ADR-007). The
selection report is stored in database/ml/rules_v2.json so the outcome is auditable.
The model uses the 15 features alone.

Thresholds come from training rows only. The frozen file is checked by `verify_rules`,
which re-runs the selection from the training split.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..build import DATABASE_PATH
from .features import FeatureTable, build_feature_table, check_feature_names
from .split import SPLIT_PATH, load_seed_rows, verify_split
from .versions import V2, ScoringVersion

RULES_VERSION = "rules_v2"
RULES_PATH = SPLIT_PATH.parent / f"{RULES_VERSION}.json"
RULES_HASH_PATH = SPLIT_PATH.parent / f"{RULES_VERSION}.sha256"
TRAIN_FIRE_CAP = 0.05
MIN_FIRED_TRAIN = 20
MIN_LIFT = 2.0
DUPLICATE_RAW_FEATURES = frozenset({"device_cards_prior_24h", "ip_cards_prior_24h"})


@dataclass(frozen=True)
class RuleSpec:
    name: str
    feature: str
    reason_code: str
    description: str


# Candidate pool. Each candidate is judged by the ADR-007 criteria above.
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


def select_rules(
    table: FeatureTable,
    train_ids: set[str],
    labels: Mapping[str, int],
    specs: Sequence[RuleSpec] = RULE_SPECS,
) -> tuple[list[LearnedRule], list[dict[str, Any]]]:
    """Apply the ADR-007 criteria to training rows only.

    Returns the rules that pass, and a report with the statistics and the reason each
    candidate was kept or dropped.
    """
    train_labels = [labels[t] for t in train_ids]
    base_rate = sum(train_labels) / len(train_labels)
    column = {name: i for i, name in enumerate(table.names)}

    kept: list[LearnedRule] = []
    report: list[dict[str, Any]] = []
    for spec in specs:
        try:
            rule = learn_thresholds(table, train_ids, [spec])[0]
        except ValueError as error:
            # A candidate that cannot meet the fire cap is dropped, not a fatal error.
            report.append(
                {
                    "name": spec.name,
                    "feature": spec.feature,
                    "threshold": None,
                    "train_fired": None,
                    "train_fraud_when_fired": None,
                    "train_precision": None,
                    "train_lift": None,
                    "kept": False,
                    "reasons_dropped": [str(error)],
                }
            )
            continue
        index = column[spec.feature]
        fired_ids = [
            txn_id
            for txn_id, row in zip(table.txn_ids, table.rows)
            if txn_id in train_ids and row[index] >= rule.threshold
        ]
        fraud_fired = sum(labels[t] for t in fired_ids)
        precision = fraud_fired / len(fired_ids) if fired_ids else 0.0
        lift = precision / base_rate if base_rate else 0.0

        reasons: list[str] = []
        if spec.feature in DUPLICATE_RAW_FEATURES:
            reasons.append("duplicates a raw count kept in the model")
        if len(fired_ids) < MIN_FIRED_TRAIN:
            reasons.append(f"fired on {len(fired_ids)} training rows (minimum {MIN_FIRED_TRAIN})")
        if lift < MIN_LIFT:
            reasons.append(f"training lift {lift:.2f} (minimum {MIN_LIFT})")

        report.append(
            {
                "name": spec.name,
                "feature": spec.feature,
                "threshold": rule.threshold,
                "train_fired": len(fired_ids),
                "train_fraud_when_fired": fraud_fired,
                "train_precision": round(precision, 4),
                "train_lift": round(lift, 4),
                "kept": not reasons,
                "reasons_dropped": reasons,
            }
        )
        if not reasons:
            kept.append(rule)
    return kept, report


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
    """Rule hits in table order. With no active rules, each row is an empty tuple."""
    results = apply_rules(table, rules)
    return [results[txn_id].hits for txn_id in table.txn_ids]


def load_learned_rules(rules_path: Path = RULES_PATH) -> list[LearnedRule]:
    """Read the frozen active rules from rules_v2.json (verify with verify_rules first)."""
    document = json.loads(rules_path.read_text(encoding="utf-8"))
    return [
        LearnedRule(
            name=rule["name"],
            feature=rule["feature"],
            threshold=float(rule["threshold"]),
            reason_code=rule["reason_code"],
            train_fire_rate=float(rule["train_fire_rate"]),
        )
        for rule in document["rules"]
    ]


def _train_ids(split_path: Path) -> tuple[set[str], str, str]:
    document = json.loads(split_path.read_text(encoding="utf-8"))
    train = {txn for txn, s in document["assignments"].items() if s == "train"}
    return train, document["assignments_sha256"], document["split_version"]


def _selection(database_path: Path, split_path: Path, version: ScoringVersion = V2) -> dict[str, Any]:
    train, split_sha, split_version = _train_ids(split_path)
    labels = {txn: fraud for txn, _, fraud in load_seed_rows(database_path, version.seed_run)}
    table = build_feature_table(database_path)
    kept, report = select_rules(table, train, labels)
    return {
        "rules_version": version.rules_version,
        "features_version": "features_v1",
        "split_version": split_version,
        "split_assignments_sha256": split_sha,
        "criteria": {
            "train_fire_cap": TRAIN_FIRE_CAP,
            "min_fired_train": MIN_FIRED_TRAIN,
            "min_lift": MIN_LIFT,
            "duplicate_raw_features": sorted(DUPLICATE_RAW_FEATURES),
        },
        "candidates": report,
        "rules": [
            {
                "name": rule.name,
                "feature": rule.feature,
                "threshold": rule.threshold,
                "reason_code": rule.reason_code,
                "train_fire_rate": rule.train_fire_rate,
            }
            for rule in kept
        ],
    }


def write_rules(
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    hash_path: Path | None = None,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Run the selection on training rows and freeze the rules. Refuses to overwrite."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    hash_path = hash_path or version.rules_hash_path
    if rules_path.exists() or hash_path.exists():
        raise FileExistsError(f"{rules_path.name} already exists. The rules are frozen; create a new version.")
    problems = verify_split(database_path, split_path, version.split_hash_path, seed_run=version.seed_run)
    if problems:
        raise ValueError("split does not verify; refusing to select rules: " + "; ".join(problems))
    document = _selection(database_path, split_path, version)
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    rules_path.write_text(text, encoding="utf-8", newline="\n")
    file_hash = hashlib.sha256(rules_path.read_bytes()).hexdigest()
    hash_path.write_text(f"{file_hash}  {rules_path.name}\n", encoding="utf-8", newline="\n")
    return document


def verify_rules(
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    hash_path: Path | None = None,
    version: ScoringVersion = V2,
) -> list[str]:
    """Problems with the frozen rules; empty means the selection re-runs to the same result."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    hash_path = hash_path or version.rules_hash_path
    if not rules_path.exists() or not hash_path.exists():
        return [f"{rules_path.name} or its hash file is missing."]
    problems: list[str] = []
    expected = hash_path.read_text(encoding="utf-8").split()[0]
    if hashlib.sha256(rules_path.read_bytes()).hexdigest() != expected:
        problems.append("rules file hash does not match the recorded SHA-256 (file changed).")

    stored = json.loads(rules_path.read_text(encoding="utf-8"))
    rederived = _selection(database_path, split_path, version)
    if stored.get("rules_version") != version.rules_version:
        problems.append("rules file is for a different rules version.")
    if stored.get("split_assignments_sha256") != rederived["split_assignments_sha256"]:
        problems.append("rules were selected from a different split.")
    if stored.get("candidates") != rederived["candidates"]:
        problems.append("stored selection report does not match a re-run on the training split.")
    if stored.get("rules") != rederived["rules"]:
        problems.append("stored active rules do not match a re-run on the training split.")
    return problems
