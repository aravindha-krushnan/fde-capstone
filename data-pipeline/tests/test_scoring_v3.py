"""Scoring version 3 (ADR-014): split_v2, rules_v3, model_v3, and the active-rule streaming path.

Three groups:
1. The frozen v3 artifacts verify against the 5,000-row database, and the test split is refused.
2. Streaming with an ACTIVE rule equals batch (scores and reason codes). rules_v3 is empty, so this
   uses a synthetic rule on the v2 seed copy. It proves the code path that activates when a rule passes.
3. The rule-hit computation in streaming matches apply_rules for every transaction.
"""

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_pipeline.build import DATABASE_PATH, REPO_ROOT
from data_pipeline.scoring.evaluate import evaluate_split, run_evaluate
from data_pipeline.scoring.features import build_feature_table
from data_pipeline.scoring.model import (
    _labels_and_splits,
    fit_training_parameters,
    model_columns,
    model_matrix,
    verify_model,
)
from data_pipeline.scoring.rules import LearnedRule, apply_rules, verify_rules
from data_pipeline.scoring.score import compute_scores
from data_pipeline.scoring.split import SPLIT_PATH
from data_pipeline.scoring.stream import score_stored, stream_features, stream_rule_hits
from data_pipeline.scoring.versions import V2, V3

V3_DATABASE = REPO_ROOT / "database" / "copilot-5000-v3.sqlite3"


def _copy(source: Path) -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(source, path)
    return path


@unittest.skipUnless(V3_DATABASE.exists(), "the 5,000-row database is local and not in Git")
class FrozenV3Artifacts(unittest.TestCase):
    def test_v3_rules_and_model_verify(self):
        self.assertEqual(verify_rules(V3_DATABASE, version=V3), [])
        self.assertEqual(verify_model(V3_DATABASE, version=V3), [])

    def test_v3_documents_bind_to_split_v2_and_its_seed(self):
        rules = json.loads(V3.rules_path.read_text(encoding="utf-8"))
        model = json.loads(V3.model_path.read_text(encoding="utf-8"))
        split = json.loads(V3.split_path.read_text(encoding="utf-8"))
        self.assertEqual(rules["split_version"], "split_v2")
        self.assertEqual(rules["split_assignments_sha256"], split["assignments_sha256"])
        self.assertEqual(model["split_version"], "split_v2")
        self.assertEqual(model["rules_version"], "rules_v3")
        self.assertEqual(model["model_version"], "model_v3")

    def test_v3_test_split_is_refused_for_evaluation(self):
        document = json.loads(V3.model_path.read_text(encoding="utf-8"))
        with self.assertRaises(ValueError) as caught:
            evaluate_split("test", document, V3_DATABASE, version=V3)
        self.assertIn("ADR-014", str(caught.exception))

    def test_v3_test_split_refusal_writes_nothing(self):
        db = _copy(V3_DATABASE)
        with self.assertRaises(ValueError):
            run_evaluate("test", final=True, database_path=db, version=V3)
        connection = sqlite3.connect(db)
        try:
            recorded = connection.execute(
                "SELECT COUNT(*) FROM metadata WHERE key IN ('test_evaluation', 'test_evaluation_reruns')"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(recorded, 0)

    def test_v3_validation_evaluation_runs(self):
        document = json.loads(V3.model_path.read_text(encoding="utf-8"))
        result = evaluate_split("validation", document, V3_DATABASE, version=V3)
        self.assertEqual(result["rows"], 1000)
        self.assertEqual(result["fraud"], 299)

    def test_default_version_is_still_v2(self):
        self.assertEqual(V2.rules_version, "rules_v2")
        self.assertEqual(V2.model_version, "model_v2")
        self.assertEqual(V2.allow_test_split, True)
        self.assertEqual(V3.allow_test_split, False)


class ActiveRuleStreamingAgreesWithBatch(unittest.TestCase):
    """A synthetic rule is applied in batch and in streaming; the results must match.

    Uses the v2 seed copy (split_v1). The rule is not frozen and is not part of any version; it exists
    only to exercise the active-rule path that a passing rule in rules_v3 would use.
    """

    RULE = LearnedRule(
        name="synthetic_card_burst",
        feature="card_txns_prior_1h",
        threshold=1.0,
        reason_code="CARD_BURST_1H",
        train_fire_rate=0.0,
    )

    @classmethod
    def setUpClass(cls):
        table = build_feature_table(DATABASE_PATH)
        rules = [cls.RULE]
        matrix = model_matrix(table, rules)
        labels, assignment = _labels_and_splits(SPLIT_PATH, DATABASE_PATH)
        parameters = fit_training_parameters(matrix, labels, assignment, 1.0)
        cls.document = {
            "model_version": "synthetic_active_rule",
            "feature_names": list(model_columns(table, rules)),
            "C": 1.0,
            **parameters,
        }
        cls.batch = compute_scores(table, cls.document, rules)
        cls.table = table

    def test_stream_rule_hits_equal_apply_rules_for_every_transaction(self):
        hits = apply_rules(self.table, [self.RULE])
        db = _copy(DATABASE_PATH)
        connection = sqlite3.connect(db)
        connection.row_factory = sqlite3.Row
        try:
            for row in connection.execute("SELECT * FROM transactions"):
                values = stream_features(connection, dict(row))
                self.assertEqual(stream_rule_hits(values, [self.RULE]), hits[row["txn_id"]].hits, row["txn_id"])
        finally:
            connection.close()

    def test_streamed_scores_and_reason_codes_equal_batch_with_an_active_rule(self):
        db = _copy(DATABASE_PATH)
        connection = sqlite3.connect(db)
        connection.row_factory = sqlite3.Row
        checked = 0
        try:
            for txn_id in list(self.batch)[:300]:
                score, codes, _ = score_stored(connection, txn_id, self.document, [self.RULE])
                expected = self.batch[txn_id]
                self.assertAlmostEqual(score, expected.score, places=9, msg=txn_id)
                self.assertEqual(tuple(codes), expected.reason_codes, txn_id)
                checked += 1
        finally:
            connection.close()
        self.assertEqual(checked, 300)

    def test_the_rule_actually_fires_somewhere(self):
        # Guards against the agreement tests passing only because the rule never fires.
        hits = apply_rules(self.table, [self.RULE])
        self.assertTrue(any(result.hits == (1,) for result in hits.values()))


if __name__ == "__main__":
    unittest.main()
