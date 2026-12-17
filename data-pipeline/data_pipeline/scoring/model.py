"""Fraud model: logistic regression on features_v1 and rules_v1 (scoring plan, Phase 4).

Version: model_v1.

- Inputs: the 15 features plus the 0/1 hit of each rule (ADR-004). Labels are used only
  as the training target, never as inputs.
- Fit: on the TRAINING split only. Inputs are standardised with training means and
  scales, which are stored with the model.
- Regularisation strength C: chosen on the VALIDATION split by log loss (a measure of
  probability quality). Recall and precision are not used to choose C, so the
  recall target cannot steer the model. Ties go to the smaller C.
- Reason codes: rule codes that fired, plus the largest positive feature contributions
  (coefficient x standardised value).
- Frozen as database/ml/model_v1.json with a SHA-256 sidecar. `verify_model` refits
  from the training split and checks the stored coefficients.
"""

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss

from ..build import DATABASE_PATH
from .features import FEATURES_VERSION, FeatureTable, build_feature_table
from .rules import RULES_PATH, LearnedRule, load_learned_rules, rule_matrix, verify_rules
from .split import SPLIT_PATH, load_seed_rows, verify_split
from .versions import V2, ScoringVersion

MODEL_VERSION = V2.model_version
MODEL_PATH = V2.model_path
MODEL_HASH_PATH = V2.model_hash_path
C_GRID = (0.01, 0.1, 1.0, 10.0)
TOLERANCE = 1e-6


def model_columns(table: FeatureTable, rules: Sequence[LearnedRule]) -> tuple[str, ...]:
    return tuple(table.names) + tuple(f"rule_{rule.name}" for rule in rules)


def model_matrix(table: FeatureTable, rules: Sequence[LearnedRule]) -> dict[str, list[float]]:
    """Map txn_id to its model inputs: features followed by rule hits."""
    hits = dict(zip(table.txn_ids, rule_matrix(table, rules)))
    return {
        txn_id: list(values) + [float(h) for h in hits[txn_id]]
        for txn_id, values in zip(table.txn_ids, table.rows)
    }


def _labels_and_splits(
    split_path: Path, database_path: Path, seed_run: Path = V2.seed_run
) -> tuple[dict[str, int], dict[str, str]]:
    labels = {txn: fraud for txn, _, fraud in load_seed_rows(database_path, seed_run)}
    assignment = json.loads(split_path.read_text(encoding="utf-8"))["assignments"]
    return labels, assignment


def _standardise_fit(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    means = X.mean(axis=0)
    scales = X.std(axis=0)
    scales = np.where(scales == 0, 1.0, scales)  # constant columns stay at zero
    return means, scales


def _fit(X: np.ndarray, y: np.ndarray, C: float) -> LogisticRegression:
    # scikit-learn 1.10 deprecates C in favour of alpha = 1/C (same optimum).
    model = LogisticRegression(alpha=1.0 / C, solver="lbfgs", max_iter=5000)
    model.fit(X, y)
    return model


def _split_arrays(
    matrix: Mapping[str, list[float]], labels: Mapping[str, int], assignment: Mapping[str, str], which: str
) -> tuple[list[str], np.ndarray, np.ndarray]:
    ids = [t for t in sorted(matrix) if assignment.get(t) == which]
    X = np.array([matrix[t] for t in ids], dtype=float)
    y = np.array([labels[t] for t in ids], dtype=int)
    return ids, X, y


def select_c(
    matrix: Mapping[str, list[float]],
    labels: Mapping[str, int],
    assignment: Mapping[str, str],
) -> tuple[float, dict[str, float]]:
    """Fit on training rows for each C; pick the C with the lowest validation log loss."""
    _, X_train, y_train = _split_arrays(matrix, labels, assignment, "train")
    _, X_val, y_val = _split_arrays(matrix, labels, assignment, "validation")
    means, scales = _standardise_fit(X_train)
    Z_train = (X_train - means) / scales
    Z_val = (X_val - means) / scales
    losses: dict[str, float] = {}
    best_c, best_loss = None, math.inf
    for C in C_GRID:
        model = _fit(Z_train, y_train, C)
        loss = float(log_loss(y_val, model.predict_proba(Z_val)[:, 1], labels=[0, 1]))
        losses[str(C)] = round(loss, 8)
        if loss < best_loss:  # strictly lower only, so ties keep the smaller C
            best_c, best_loss = C, loss
    assert best_c is not None
    return best_c, losses


def fit_training_parameters(
    matrix: Mapping[str, list[float]],
    labels: Mapping[str, int],
    assignment: Mapping[str, str],
    C: float,
) -> dict[str, Any]:
    """Fit on TRAINING rows only. Labels of other rows are never read."""
    _, X_train, y_train = _split_arrays(matrix, labels, assignment, "train")
    means, scales = _standardise_fit(X_train)
    model = _fit((X_train - means) / scales, y_train, C)
    return {
        "means": [float(v) for v in means],
        "scales": [float(v) for v in scales],
        "coefficients": [float(v) for v in model.coef_[0]],
        "intercept": float(model.intercept_[0]),
        "train_rows": int(len(y_train)),
        "train_fraud": int(y_train.sum()),
    }


def fit_model_v1(
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Select C on validation, fit on training, and return the full model document."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    table = build_feature_table(database_path)
    rules = load_learned_rules(rules_path)
    names = model_columns(table, rules)
    matrix = model_matrix(table, rules)
    labels, assignment = _labels_and_splits(split_path, database_path, version.seed_run)

    C, losses = select_c(matrix, labels, assignment)
    parameters = fit_training_parameters(matrix, labels, assignment, C)
    split_doc = json.loads(split_path.read_text(encoding="utf-8"))
    return {
        "model_version": version.model_version,
        "features_version": FEATURES_VERSION,
        "rules_version": version.rules_version,
        "rules_file_sha256": hashlib.sha256(rules_path.read_bytes()).hexdigest(),
        "split_version": split_doc["split_version"],
        "split_assignments_sha256": split_doc["assignments_sha256"],
        "method": "logistic regression (lbfgs), standardised inputs, fit on training split",
        "selection": {"metric": "validation log loss", "grid": list(C_GRID), "losses": losses},
        "C": C,
        "feature_names": list(names),
        **parameters,
    }


def predict_proba(document: Mapping[str, Any], inputs: Mapping[str, list[float]]) -> dict[str, float]:
    """Score probability per transaction from the stored parameters."""
    means = np.array(document["means"])
    scales = np.array(document["scales"])
    coef = np.array(document["coefficients"])
    intercept = document["intercept"]
    scores: dict[str, float] = {}
    for txn_id, values in inputs.items():
        z = (np.array(values, dtype=float) - means) / scales
        logit = float(z @ coef + intercept)
        scores[txn_id] = 1.0 / (1.0 + math.exp(-logit))
    return scores


def explain(
    document: Mapping[str, Any],
    values: Sequence[float],
    rules: Sequence[LearnedRule],
    rule_hits: Sequence[int],
    top_features: int = 3,
) -> dict[str, Any]:
    """Reason codes for one transaction: fired rules and the largest feature pushes up."""
    means = np.array(document["means"])
    scales = np.array(document["scales"])
    coef = np.array(document["coefficients"])
    names = document["feature_names"]
    z = (np.array(values, dtype=float) - means) / scales
    contributions = coef * z
    column = {name: i for i, name in enumerate(names)}
    # A rule gives a reason code only when it fired AND its learned weight pushes the score up.
    # A fired rule with a negative weight adds no reason (the feature it came from explains it).
    rule_codes = [
        rule.reason_code
        for rule, hit in zip(rules, rule_hits)
        if hit and contributions[column[f"rule_{rule.name}"]] > 0
    ]
    feature_pushes = sorted(
        ((names[i], float(contributions[i])) for i in range(len(names)) if not names[i].startswith("rule_")),
        key=lambda item: -item[1],
    )
    pushes = [(name, round(value, 4)) for name, value in feature_pushes[:top_features] if value > 0]
    return {"rule_reason_codes": rule_codes, "top_feature_pushes": pushes}


def write_model(
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    model_path: Path | None = None,
    hash_path: Path | None = None,
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Fit and freeze the model. Refuses to overwrite. Requires verified split and rules."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    model_path = model_path or version.model_path
    hash_path = hash_path or version.model_hash_path
    if model_path.exists() or hash_path.exists():
        raise FileExistsError(f"{model_path.name} already exists. The model is frozen; create a new version.")
    problems = verify_split(database_path, split_path, version.split_hash_path, seed_run=version.seed_run) + verify_rules(
        database_path, split_path, rules_path, version.rules_hash_path, version
    )
    if problems:
        raise ValueError("inputs do not verify; refusing to fit: " + "; ".join(problems))
    document = fit_model_v1(database_path, split_path, rules_path, version)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    file_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    hash_path.write_text(f"{file_hash}  {model_path.name}\n", encoding="utf-8", newline="\n")
    return document


def verify_model(
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    model_path: Path | None = None,
    hash_path: Path | None = None,
    version: ScoringVersion = V2,
) -> list[str]:
    """Problems with the frozen model; empty means it re-fits to the same parameters."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    model_path = model_path or version.model_path
    hash_path = hash_path or version.model_hash_path
    if not model_path.exists() or not hash_path.exists():
        return [f"{model_path.name} or its hash file is missing."]
    problems: list[str] = []
    expected = hash_path.read_text(encoding="utf-8").split()[0]
    if hashlib.sha256(model_path.read_bytes()).hexdigest() != expected:
        problems.append("model file hash does not match the recorded SHA-256 (file changed).")

    stored = json.loads(model_path.read_text(encoding="utf-8"))
    if stored.get("model_version") != version.model_version:
        problems.append("model file is for a different model version.")
    refit = fit_model_v1(database_path, split_path, rules_path, version)
    if stored["feature_names"] != refit["feature_names"]:
        problems.append("feature columns differ from the current features and rules.")
    if stored["C"] != refit["C"]:
        problems.append("regularisation C differs from the value selected on validation.")
    if stored["split_assignments_sha256"] != refit["split_assignments_sha256"]:
        problems.append("model was fitted on a different split.")
    if stored["rules_file_sha256"] != refit["rules_file_sha256"]:
        problems.append("model was fitted with a different rules file.")
    for key in ("coefficients", "means", "scales"):
        if not np.allclose(stored[key], refit[key], rtol=TOLERANCE, atol=TOLERANCE):
            problems.append(f"stored {key} do not match a refit from the training split.")
    if not math.isclose(stored["intercept"], refit["intercept"], rel_tol=TOLERANCE, abs_tol=TOLERANCE):
        problems.append("stored intercept does not match a refit from the training split.")
    return problems


def evaluate_on_split(
    document: Mapping[str, Any],
    database_path: Path = DATABASE_PATH,
    split_path: Path | None = None,
    rules_path: Path | None = None,
    which: str = "validation",
    version: ScoringVersion = V2,
) -> dict[str, Any]:
    """Log loss and score summary for one split. Reporting only; not used to tune anything."""
    split_path = split_path or version.split_path
    rules_path = rules_path or version.rules_path
    if which == "test" and not version.allow_test_split:
        raise ValueError(f"the test split is not read for {version.rules_version} (ADR-014).")
    table = build_feature_table(database_path)
    rules = load_learned_rules(rules_path)
    matrix = model_matrix(table, rules)
    labels, assignment = _labels_and_splits(split_path, database_path, version.seed_run)
    ids, X, y = _split_arrays(matrix, labels, assignment, which)
    scores = predict_proba(document, {t: matrix[t] for t in ids})
    p = np.array([scores[t] for t in ids])
    return {
        "split": which,
        "rows": len(ids),
        "fraud": int(y.sum()),
        "log_loss": round(float(log_loss(y, p, labels=[0, 1])), 6),
    }
