import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_copy import seed_copy  # noqa: E402
from data_pipeline.scoring.evaluate import (
    FINAL_KEY,
    RERUN_KEY,
    FinalEvaluationAlreadyRun,
    evaluate_split,
    run_evaluate,
)
from data_pipeline.scoring.features import FEATURE_NAMES
from data_pipeline.scoring.model import MODEL_PATH
from data_pipeline.scoring.score import (
    FEATURE_REASON_CODES,
    NO_POSITIVE_DRIVER,
    alert_set,
    reason_codes_for,
    run_score,
)

CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")


class ReasonCodeMappingTests(unittest.TestCase):
    def test_every_feature_has_a_valid_code_for_each_side_of_its_mean(self):
        self.assertEqual(set(FEATURE_REASON_CODES), set(FEATURE_NAMES))
        for above, below in FEATURE_REASON_CODES.values():
            self.assertRegex(above, CODE)
            self.assertRegex(below, CODE)
            self.assertNotEqual(above, below)
        self.assertRegex(NO_POSITIVE_DRIVER, CODE)

    def test_a_daytime_transaction_is_never_labelled_night(self):
        # Night has a negative weight, so a daytime transaction (below the mean) raises the score.
        names = ("is_night_utc",)
        document = {
            "feature_names": list(names),
            "means": [0.22],
            "scales": [0.42],
            "coefficients": [-0.30],
            "intercept": 0.0,
        }
        codes = reason_codes_for(document, [0.0], [], [])
        self.assertEqual(codes, ("DAYTIME_TRANSACTION",))
        night_codes = reason_codes_for(document, [1.0], [], [])
        self.assertEqual(night_codes, (NO_POSITIVE_DRIVER,))


class AlertBudgetTests(unittest.TestCase):
    def test_top_share_is_flagged(self):
        scores = {f"T{i}": i / 10 for i in range(10)}
        self.assertEqual(alert_set(scores, 0.3), {"T9", "T8", "T7"})

    def test_ties_are_broken_by_id_so_the_result_is_deterministic(self):
        scores = {"B": 0.5, "A": 0.5, "C": 0.1, "D": 0.1}
        self.assertEqual(alert_set(scores, 0.5), {"A", "B"})


class _CopyTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.db = seed_copy(self.temp)

    def tearDown(self):
        shutil.rmtree(self.temp)

    def _meta(self, key):
        connection = sqlite3.connect(self.db)
        try:
            row = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        finally:
            connection.close()
        return row[0] if row else None


class ScoreCommandTests(_CopyTestCase):
    def setUp(self):
        super().setUp()
        connection = sqlite3.connect(self.db)
        connection.execute("DROP TABLE IF EXISTS scores")  # start from an empty scores table
        connection.commit()
        connection.close()

    def test_every_transaction_is_scored_once_with_a_valid_reason_code(self):
        result = run_score(self.db)
        self.assertEqual(result["rows_scored"], 1000)
        self.assertEqual(result["rows_written"], 1000)
        self.assertEqual(result["alerts"], 250)  # 25% of 1000
        connection = sqlite3.connect(self.db)
        try:
            rows = connection.execute("SELECT score, alert, reason_codes, rules_version, model_version FROM scores").fetchall()
        finally:
            connection.close()
        self.assertEqual(len(rows), 1000)
        self.assertTrue(all(0.0 <= score <= 1.0 for score, *_ in rows))
        self.assertEqual(sum(alert for _, alert, *_ in rows), 250)
        for _, _, codes, rules_version, model_version in rows:
            self.assertEqual(rules_version, "rules_v2")
            self.assertEqual(model_version, "model_v2")
            codes = json.loads(codes)
            self.assertGreaterEqual(len(codes), 1)
            self.assertTrue(all(CODE.match(c) for c in codes))

    def test_replaying_the_same_scoring_writes_nothing_new(self):
        run_score(self.db)
        again = run_score(self.db)
        self.assertEqual(again["rows_written"], 0)
        self.assertEqual(again["rows_scored"], 1000)


class EvaluateTests(_CopyTestCase):
    def setUp(self):
        super().setUp()
        # The real database may already hold the one-time test record. Clear it in the
        # copy only, so each test starts from "no test run yet".
        connection = sqlite3.connect(self.db)
        connection.execute("DELETE FROM metadata WHERE key IN (?, ?)", (FINAL_KEY, RERUN_KEY))
        connection.commit()
        connection.close()

    def test_validation_report_does_not_write_anything(self):
        before = self._meta(FINAL_KEY)
        result = run_evaluate("validation", database_path=self.db)
        self.assertEqual(result["rows"], 200)
        self.assertEqual(result["headline_budget"], 0.25)
        self.assertEqual(self._meta(FINAL_KEY), before)
        self.assertIsNone(self._meta(RERUN_KEY))

    def test_test_split_needs_final(self):
        with self.assertRaises(ValueError):
            run_evaluate("test", final=False, database_path=self.db)

    def test_one_time_test_run_is_recorded_then_refused_without_rerun(self):
        first = run_evaluate("test", final=True, database_path=self.db)
        self.assertEqual(first["rows"], 200)
        record = json.loads(self._meta(FINAL_KEY))
        self.assertEqual(record["model_version"], "model_v2")
        self.assertEqual(record["result"]["split"], "test")
        with self.assertRaises(FinalEvaluationAlreadyRun):
            run_evaluate("test", final=True, database_path=self.db)

    def test_rerun_is_allowed_only_with_the_flag_and_is_logged(self):
        run_evaluate("test", final=True, database_path=self.db)
        original = self._meta(FINAL_KEY)
        second = run_evaluate("test", final=True, rerun=True, database_path=self.db)
        self.assertEqual(second["recorded"], "rerun (logged)")
        self.assertEqual(self._meta(FINAL_KEY), original)  # the first record is kept
        log = json.loads(self._meta(RERUN_KEY))
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["result"]["split"], "test")

    def test_evaluate_split_counts_and_budgets_are_consistent(self):
        model_document = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        result = evaluate_split("validation", model_document, database_path=self.db)
        budgets = {b["budget"]: b for b in result["budgets"]}
        self.assertEqual(budgets[0.25]["alerts"], 50)
        self.assertLessEqual(budgets[0.10]["fraud_caught"], budgets[0.30]["fraud_caught"])
        self.assertEqual(result["flagged_with_reason_code"], result["flagged_total"])


if __name__ == "__main__":
    unittest.main()
