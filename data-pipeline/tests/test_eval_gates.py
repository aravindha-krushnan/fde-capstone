"""Unit tests for the non-model evaluation gates (evals/gates.py). Pure functions only; no model call."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.gates import completeness_agreement, confusion  # noqa: E402


class ConfusionTests(unittest.TestCase):
    def test_counts_and_rates_on_a_hand_worked_set(self):
        pairs = [(True, True), (True, True), (True, False), (False, True), (False, False), (False, False)]
        counts = confusion(pairs)
        self.assertEqual((counts["tp"], counts["fp"], counts["fn"], counts["tn"]), (2, 1, 1, 2))
        self.assertEqual(counts["precision"], round(2 / 3, 4))
        self.assertEqual(counts["recall"], round(2 / 3, 4))

    def test_precision_is_undefined_when_nothing_is_flagged(self):
        counts = confusion([(False, True), (False, False)])
        self.assertIsNone(counts["precision"])
        self.assertEqual(counts["recall"], 0.0)

    def test_recall_is_undefined_when_nothing_is_positive(self):
        counts = confusion([(True, False), (False, False)])
        self.assertIsNone(counts["recall"])
        self.assertEqual(counts["precision"], 0.0)

    def test_empty_input_gives_undefined_rates(self):
        counts = confusion([])
        self.assertIsNone(counts["precision"])
        self.assertIsNone(counts["recall"])


class CompletenessAgreementTests(unittest.TestCase):
    def test_agreement_when_drafted_exactly_when_complete(self):
        result = completeness_agreement([(True, True), (False, False), (True, True)])
        self.assertEqual(result["disagreeing"], 0)
        self.assertEqual(result["complete"], 2)

    def test_complete_but_refused_is_a_disagreement(self):
        result = completeness_agreement([(True, False), (True, True)])
        self.assertEqual(result["disagreeing"], 1)

    def test_incomplete_but_drafted_is_a_disagreement(self):
        result = completeness_agreement([(False, True)])
        self.assertEqual(result["disagreeing"], 1)


if __name__ == "__main__":
    unittest.main()
