import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.scoring.features import FeatureTable, build_feature_table
from data_pipeline.scoring.rules import (
    RULE_SPECS,
    RULES_HASH_PATH,
    RULES_PATH,
    TRAIN_FIRE_CAP,
    LearnedRule,
    RuleSpec,
    apply_rules,
    learn_thresholds,
    rule_matrix,
    verify_rules,
    write_rules,
)
from data_pipeline.scoring.split import SPLIT_PATH


def _table(values_by_txn: dict[str, dict[str, float]], names: tuple[str, ...]) -> FeatureTable:
    txn_ids = tuple(values_by_txn)
    rows = tuple(tuple(values_by_txn[t][n] for n in names) for t in txn_ids)
    return FeatureTable(version="test", names=names, txn_ids=txn_ids, rows=rows)


class ThresholdLearningTests(unittest.TestCase):
    NAMES = ("feature_a",)
    SPECS = (RuleSpec("a_rule", "feature_a", "A_CODE", "test"),)

    def test_threshold_is_the_smallest_value_within_the_cap(self):
        values = {f"T{i}": {"feature_a": float(i)} for i in range(100)}  # 0..99
        table = _table(values, self.NAMES)
        learned = learn_thresholds(table, set(values), self.SPECS, cap=0.05)[0]
        # Values >= 95 are 5 of 100 rows (5%), values >= 94 are 6 (6%).
        self.assertEqual(learned.threshold, 95.0)
        self.assertLessEqual(learned.train_fire_rate, 0.05)

    def test_only_training_rows_set_the_threshold(self):
        values = {f"T{i}": {"feature_a": float(i)} for i in range(100)}
        train = {f"T{i}" for i in range(50)}  # values 0..49 only
        table = _table(values, self.NAMES)
        learned = learn_thresholds(table, train, self.SPECS, cap=0.05)[0]
        # Among 0..49, the top 5% are 47..49 -> smallest threshold with rate <= 5% is 48.
        self.assertEqual(learned.threshold, 48.0)

    def test_changing_non_training_rows_does_not_move_the_threshold(self):
        values = {f"T{i}": {"feature_a": float(i)} for i in range(100)}
        train = {f"T{i}" for i in range(60)}
        before = learn_thresholds(_table(values, self.NAMES), train, self.SPECS)[0]
        for i in range(60, 100):
            values[f"T{i}"]["feature_a"] = 10_000.0  # extreme values outside training
        after = learn_thresholds(_table(values, self.NAMES), train, self.SPECS)[0]
        self.assertEqual(before, after)

    def test_zero_heavy_feature_gets_a_positive_threshold(self):
        values = {f"T{i}": {"feature_a": 0.0 if i < 97 else 1.0} for i in range(100)}
        learned = learn_thresholds(_table(values, self.NAMES), set(values), self.SPECS, cap=0.05)[0]
        self.assertEqual(learned.threshold, 1.0)  # 0 would fire everywhere


class RuleBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.rules = [
            LearnedRule("amount_above_customer_normal", "amount_vs_customer_median_log", 2.0,
                        "AMOUNT_ABOVE_CUSTOMER_NORMAL", 0.05),
            LearnedRule("device_shared_by_many_cards", "device_cards_prior_24h", 3.0,
                        "DEVICE_USED_BY_MANY_CARDS", 0.05),
        ]
        self.names = ("amount_vs_customer_median_log", "device_cards_prior_24h")
        self.table = _table(
            {
                "FIRES_BOTH": {"amount_vs_customer_median_log": 2.5, "device_cards_prior_24h": 4},
                "FIRES_ONE": {"amount_vs_customer_median_log": 0.1, "device_cards_prior_24h": 3},
                "FIRES_NONE": {"amount_vs_customer_median_log": 1.9, "device_cards_prior_24h": 2},
            },
            self.names,
        )

    def test_rule_fires_at_or_above_threshold_only(self):
        results = apply_rules(self.table, self.rules)
        self.assertEqual(results["FIRES_BOTH"].hits, (1, 1))
        self.assertEqual(results["FIRES_ONE"].hits, (0, 1))
        self.assertEqual(results["FIRES_NONE"].hits, (0, 0))

    def test_fired_rules_give_their_reason_codes(self):
        results = apply_rules(self.table, self.rules)
        self.assertEqual(
            results["FIRES_BOTH"].reason_codes,
            ("AMOUNT_ABOVE_CUSTOMER_NORMAL", "DEVICE_USED_BY_MANY_CARDS"),
        )
        self.assertEqual(results["FIRES_ONE"].reason_codes, ("DEVICE_USED_BY_MANY_CARDS",))
        self.assertEqual(results["FIRES_NONE"].reason_codes, ())

    def test_every_hit_has_a_reason_code_and_matrix_is_binary(self):
        results = apply_rules(self.table, self.rules)
        for result in results.values():
            self.assertEqual(len(result.hits), len(self.rules))
            self.assertTrue(set(result.hits) <= {0, 1})
            self.assertEqual(sum(result.hits), len(result.reason_codes))
        matrix = rule_matrix(self.table, self.rules)
        self.assertEqual(matrix, [(1, 1), (0, 1), (0, 0)])


class SeedRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = build_feature_table(DATABASE_PATH)
        cls.train = {t for t, s in json.loads(SPLIT_PATH.read_text(encoding="utf-8"))["assignments"].items()
                     if s == "train"}

    def test_learned_rules_respect_the_fire_cap_on_training_rows(self):
        learned = learn_thresholds(self.table, self.train)
        self.assertEqual(len(learned), len(RULE_SPECS))
        for rule in learned:
            self.assertLessEqual(rule.train_fire_rate, TRAIN_FIRE_CAP, rule.name)

    def test_rules_fire_on_every_seed_row_as_binary(self):
        learned = learn_thresholds(self.table, self.train)
        results = apply_rules(self.table, learned)
        self.assertEqual(len(results), 1000)
        for result in results.values():
            self.assertTrue(set(result.hits) <= {0, 1})


class CommittedRulesTests(unittest.TestCase):
    def test_rules_files_exist_and_verify(self):
        self.assertTrue(RULES_PATH.exists(), f"missing {RULES_PATH}")
        self.assertTrue(RULES_HASH_PATH.exists(), f"missing {RULES_HASH_PATH}")
        self.assertEqual(verify_rules(DATABASE_PATH, SPLIT_PATH, RULES_PATH, RULES_HASH_PATH), [])

    def test_tampered_threshold_is_detected(self):
        temp = Path(tempfile.mkdtemp())
        try:
            copy_rules = temp / RULES_PATH.name
            copy_hash = temp / RULES_HASH_PATH.name
            shutil.copy(RULES_PATH, copy_rules)
            shutil.copy(RULES_HASH_PATH, copy_hash)
            document = json.loads(copy_rules.read_text(encoding="utf-8"))
            document["rules"][0]["threshold"] = document["rules"][0]["threshold"] + 1.0
            copy_rules.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            problems = verify_rules(DATABASE_PATH, SPLIT_PATH, copy_rules, copy_hash)
            self.assertTrue(any("hash does not match" in p for p in problems), problems)
        finally:
            shutil.rmtree(temp)

    def test_write_refuses_to_overwrite(self):
        temp = Path(tempfile.mkdtemp())
        try:
            rules_path = temp / "rules_test.json"
            hash_path = temp / "rules_test.sha256"
            rules_path.write_text("{}", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_rules(DATABASE_PATH, SPLIT_PATH, rules_path, hash_path)
        finally:
            shutil.rmtree(temp)


if __name__ == "__main__":
    unittest.main()
