"""Tests for dispute evidence, golden-set evaluation and the search CLI (retrieval plan, Phases 5-8).

Runs on temporary copies of the seed database. Expected values are checked against the seed
structure, not against the retrieval scores, so the tests do not depend on ranking details.
"""

import contextlib
import io
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.cli import main
from data_pipeline.search.authz import AccessDenied, Principal
from data_pipeline.search.evaluate import GOLDEN_PHRASE, evaluate_retrieval
from data_pipeline.search.evidence import REQUIRED_EVIDENCE, dispute_evidence
from data_pipeline.search.index import rebuild_index


def _copy() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    rebuild_index(path)
    return path


def _query(db: Path, sql: str, params=()):
    connection = sqlite3.connect(db)
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


class DisputeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.db = _copy()
        self.analyst = Principal("analyst")

    def test_unknown_dispute_is_reported(self):
        self.assertEqual(dispute_evidence(self.db, "DISP-9999999", self.analyst)["status"], "unknown_dispute")

    def test_goods_not_received_with_no_complaint_is_insufficient(self):
        dispute = _query(self.db, "SELECT dispute_id FROM disputes WHERE reason_code = 'goods_not_received' ORDER BY dispute_id LIMIT 1")[0][0]
        result = dispute_evidence(self.db, dispute, self.analyst)
        self.assertEqual(result["required"], list(REQUIRED_EVIDENCE["goods_not_received"]))
        self.assertIn("merchant_evidence", result["present"])
        expected_status = "complete" if "complaint" in result["present"] else "insufficient"
        self.assertEqual(result["status"], expected_status)
        self.assertEqual(result["missing"], [] if expected_status == "complete" else ["complaint"])

    def test_every_item_is_a_citation(self):
        dispute = _query(self.db, "SELECT dispute_id FROM disputes ORDER BY dispute_id LIMIT 1")[0][0]
        for item in dispute_evidence(self.db, dispute, self.analyst)["items"]:
            self.assertRegex(item["citation"], r"^[A-Z]+-\d+ chunk \d+ \[\d+:\d+\]$")

    def test_merchant_user_sees_own_merchant_dispute(self):
        dispute, merchant = _query(
            self.db,
            "SELECT disp.dispute_id, t.merchant_id FROM disputes disp JOIN transactions t ON t.txn_id = disp.txn_id ORDER BY disp.dispute_id LIMIT 1",
        )[0]
        result = dispute_evidence(self.db, dispute, Principal("merchant_user", merchant))
        self.assertNotEqual(result["status"], "unknown_dispute")

    def test_merchant_user_asking_about_another_merchants_dispute_is_denied(self):
        dispute, merchant = _query(
            self.db,
            "SELECT disp.dispute_id, t.merchant_id FROM disputes disp JOIN transactions t ON t.txn_id = disp.txn_id ORDER BY disp.dispute_id LIMIT 1",
        )[0]
        other = _query(self.db, "SELECT merchant_id FROM transactions WHERE merchant_id <> ? LIMIT 1", (merchant,))[0][0]
        with self.assertRaises(AccessDenied):
            dispute_evidence(self.db, dispute, Principal("merchant_user", other))


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.db = _copy()

    def test_golden_phrases_never_contain_identifiers_or_labels(self):
        for phrase in GOLDEN_PHRASE.values():
            self.assertIsNone(re.search(r"DISP|TXN|EVID|gt_|ring", phrase, re.IGNORECASE))

    def test_report_covers_every_dispute_with_bounded_metrics(self):
        result = evaluate_retrieval(self.db)
        self.assertEqual(result["disputes"], 50)
        self.assertEqual(len(result["rows"]), 50)
        self.assertTrue(0.0 <= result["mean_recall_at_k"] <= 1.0)
        self.assertTrue(0.0 <= result["mean_search_completeness"] <= 1.0)
        self.assertEqual(result["linked_complete"] + result["linked_insufficient"], 50)
        self.assertLessEqual(result["latency_ms_p50"], result["latency_ms_p95"])

    def test_control_without_filters_is_reported(self):
        result = evaluate_retrieval(self.db)
        self.assertTrue(0.0 <= result["control_mean_recall_at_k_no_filters"] <= 1.0)
        self.assertTrue(0 <= result["control_disputes_full_recall_no_filters"] <= 50)
        # The filters are the point of the control: unfiltered recall should not exceed filtered recall.
        self.assertLessEqual(result["control_mean_recall_at_k_no_filters"], result["mean_recall_at_k"])

    def test_misses_are_listed_not_hidden(self):
        result = evaluate_retrieval(self.db)
        self.assertEqual(len(result["disputes_missed"]), 50 - result["disputes_with_full_recall"])

    def test_evaluation_is_repeatable(self):
        first = evaluate_retrieval(self.db)
        second = evaluate_retrieval(self.db)
        self.assertEqual(
            [(r["dispute_id"], r["recall_at_k"]) for r in first["rows"]],
            [(r["dispute_id"], r["recall_at_k"]) for r in second["rows"]],
        )


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.db = _copy()

    def _run(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main([*args, "--db", str(self.db)])
        return code, out.getvalue()

    def test_index_command_rebuilds(self):
        code, output = self._run("index")
        self.assertEqual(code, 0)
        self.assertIn("chunks from", output)

    def test_search_command_prints_citations(self):
        code, output = self._run("search", "delivery order")
        self.assertEqual(code, 0)
        self.assertIn("Status:", output)

    def test_search_command_refuses_other_merchant(self):
        merchant = _query(self.db, "SELECT merchant_id FROM search_docs WHERE merchant_id IS NOT NULL ORDER BY doc_id LIMIT 1")[0][0]
        code, output = self._run("search", "delivery", "--role", "merchant_user", "--merchant-scope", merchant, "--merchant", "M-0")
        self.assertEqual(code, 3)
        self.assertIn("DENIED", output)

    def test_dispute_evidence_command_runs(self):
        dispute = _query(self.db, "SELECT dispute_id FROM disputes ORDER BY dispute_id LIMIT 1")[0][0]
        code, output = self._run("dispute-evidence", dispute)
        self.assertEqual(code, 0)
        self.assertIn(dispute, output)

    def test_eval_command_runs(self):
        code, output = self._run("eval-retrieval")
        self.assertEqual(code, 0)
        self.assertIn("Mean recall at k", output)


if __name__ == "__main__":
    unittest.main()
