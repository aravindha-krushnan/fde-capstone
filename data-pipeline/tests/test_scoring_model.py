import json
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.scoring.features import FORBIDDEN_FEATURE_TOKENS, FeatureTable
from data_pipeline.scoring.model import (
    C_GRID,
    MODEL_HASH_PATH,
    MODEL_PATH,
    explain,
    fit_training_parameters,
    model_columns,
    predict_proba,
    select_c,
    verify_model,
    write_model,
)
from data_pipeline.scoring.rules import LearnedRule
from data_pipeline.scoring.split import SPLIT_PATH


def _synthetic(n_train=120, n_val=60, seed_shift=0.0):
    """Two informative inputs plus noise; labels follow the first input."""
    import random

    rng = random.Random(42)
    matrix, labels, assignment = {}, {}, {}
    for i in range(n_train + n_val):
        txn = f"T{i:04d}"
        x1 = rng.gauss(0, 1) + seed_shift
        x2 = rng.gauss(0, 1)
        y = 1 if x1 + 0.3 * rng.gauss(0, 1) > 0.5 else 0
        matrix[txn] = [x1, x2]
        labels[txn] = y
        assignment[txn] = "train" if i < n_train else "validation"
    return matrix, labels, assignment


class ColumnTests(unittest.TestCase):
    def test_model_inputs_contain_no_label_or_id_source(self):
        table = FeatureTable(version="t", names=("amount",), txn_ids=("A",), rows=((1.0,),))
        rules = [LearnedRule("r", "amount", 1.0, "R_CODE", 0.1)]
        names = model_columns(table, rules)
        self.assertEqual(names, ("amount", "rule_r"))
        for name in names:
            for token in FORBIDDEN_FEATURE_TOKENS:
                self.assertNotIn(token, name.lower())


class TrainingOnlyFitTests(unittest.TestCase):
    def test_labels_outside_training_do_not_change_the_fit(self):
        matrix, labels, assignment = _synthetic()
        before = fit_training_parameters(matrix, labels, assignment, C=1.0)
        flipped = dict(labels)
        for txn, which in assignment.items():
            if which != "train":
                flipped[txn] = 1 - flipped[txn]
        after = fit_training_parameters(matrix, flipped, assignment, C=1.0)
        self.assertEqual(before["coefficients"], after["coefficients"])
        self.assertEqual(before["intercept"], after["intercept"])
        self.assertEqual(before["means"], after["means"])

    def test_scaling_uses_training_rows_only(self):
        matrix, labels, assignment = _synthetic()
        before = fit_training_parameters(matrix, labels, assignment, C=1.0)
        for txn, which in assignment.items():
            if which != "train":
                matrix[txn] = [v * 1000 for v in matrix[txn]]
        after = fit_training_parameters(matrix, labels, assignment, C=1.0)
        self.assertEqual(before["means"], after["means"])
        self.assertEqual(before["scales"], after["scales"])

    def test_training_row_count_is_reported(self):
        matrix, labels, assignment = _synthetic(n_train=120, n_val=60)
        parameters = fit_training_parameters(matrix, labels, assignment, C=1.0)
        self.assertEqual(parameters["train_rows"], 120)


class RegularisationTests(unittest.TestCase):
    def test_selected_c_is_from_the_grid_and_has_lowest_validation_loss(self):
        matrix, labels, assignment = _synthetic()
        chosen, losses = select_c(matrix, labels, assignment)
        self.assertIn(chosen, C_GRID)
        self.assertEqual(float(min(losses, key=losses.get)), chosen)

    def test_test_split_labels_do_not_change_the_choice_of_c(self):
        matrix, labels, assignment = _synthetic()
        # Move the last 30 validation rows into a "test" set and flip their labels.
        for txn in [t for t in assignment if assignment[t] == "validation"][-30:]:
            assignment[txn] = "test"
        chosen_before, losses_before = select_c(matrix, labels, assignment)
        flipped = dict(labels)
        for txn, which in assignment.items():
            if which == "test":
                flipped[txn] = 1 - flipped[txn]
        chosen_after, losses_after = select_c(matrix, flipped, assignment)
        self.assertEqual(chosen_before, chosen_after)
        self.assertEqual(losses_before, losses_after)


class ScoringTests(unittest.TestCase):
    DOC = {
        "feature_names": ["x", "rule_r"],
        "means": [0.0, 0.0],
        "scales": [1.0, 1.0],
        "coefficients": [1.0, -2.0],
        "intercept": 0.0,
    }

    def test_probabilities_are_between_zero_and_one(self):
        scores = predict_proba(self.DOC, {"A": [5.0, 0.0], "B": [-5.0, 0.0]})
        self.assertTrue(all(0.0 < p < 1.0 for p in scores.values()))
        self.assertGreater(scores["A"], scores["B"])

    def test_rule_with_negative_weight_gives_no_reason_code(self):
        rules = [LearnedRule("r", "x", 1.0, "R_CODE", 0.1)]
        result = explain(self.DOC, [2.0, 1.0], rules, [1])
        self.assertEqual(result["rule_reason_codes"], [])  # fired, but its weight pushes down

    def test_rule_with_positive_weight_gives_its_reason_code(self):
        doc = dict(self.DOC, coefficients=[1.0, 2.0])
        rules = [LearnedRule("r", "x", 1.0, "R_CODE", 0.1)]
        result = explain(doc, [2.0, 1.0], rules, [1])
        self.assertEqual(result["rule_reason_codes"], ["R_CODE"])

    def test_feature_pushes_are_positive_and_sorted(self):
        doc = dict(self.DOC, feature_names=["a", "b", "rule_r"], means=[0, 0, 0], scales=[1, 1, 1],
                   coefficients=[0.5, 2.0, 0.0])
        result = explain(doc, [1.0, 1.0, 0.0], [], [], top_features=2)
        self.assertEqual([name for name, _ in result["top_feature_pushes"]], ["b", "a"])
        self.assertTrue(all(value > 0 for _, value in result["top_feature_pushes"]))


class CommittedModelTests(unittest.TestCase):
    def test_model_files_verify_when_present(self):
        self.assertTrue(MODEL_PATH.exists(), f"missing {MODEL_PATH}")
        self.assertTrue(MODEL_HASH_PATH.exists(), f"missing {MODEL_HASH_PATH}")
        self.assertEqual(verify_model(DATABASE_PATH, SPLIT_PATH), [])

    def test_tampered_coefficient_is_detected(self):
        temp = Path(tempfile.mkdtemp())
        try:
            copy_model = temp / MODEL_PATH.name
            copy_hash = temp / MODEL_HASH_PATH.name
            shutil.copy(MODEL_PATH, copy_model)
            shutil.copy(MODEL_HASH_PATH, copy_hash)
            document = json.loads(copy_model.read_text(encoding="utf-8"))
            document["coefficients"][0] += 0.5
            copy_model.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            problems = verify_model(DATABASE_PATH, SPLIT_PATH, model_path=copy_model, hash_path=copy_hash)
            self.assertTrue(any("hash does not match" in p for p in problems), problems)
        finally:
            shutil.rmtree(temp)

    def test_write_refuses_to_overwrite(self):
        temp = Path(tempfile.mkdtemp())
        try:
            model_path = temp / "model_test.json"
            hash_path = temp / "model_test.sha256"
            model_path.write_text("{}", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_model(DATABASE_PATH, SPLIT_PATH, model_path=model_path, hash_path=hash_path)
        finally:
            shutil.rmtree(temp)

    def test_stored_model_is_finite(self):
        document = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        values = document["coefficients"] + [document["intercept"]] + document["means"] + document["scales"]
        self.assertTrue(all(math.isfinite(v) for v in values))


if __name__ == "__main__":
    unittest.main()
