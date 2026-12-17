"""Deterministic checks of the representment drafts (Requirement 2 evaluation). No model call is made.

The stored drafts come from the evidence-v2 database (the live drafting run). Seeded failures check that
the gates catch a fabricated quote and a card-number canary, so a passing result means something.
"""

import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.drafting import (
    ANALYST,
    deterministic,
    load_cases,
    quote_faithful,
    run,
)

EVIDENCE_DB = Path(__file__).resolve().parents[2] / "database" / "copilot-evidence-v2.sqlite3"
CANARY_CARD = "4111 1111 1111 1111"  # A test card number. Seeded into a letter to check the leak gate.


class StoredDrafts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.refused = load_cases(EVIDENCE_DB)

    def test_the_evidence_v2_run_has_25_drafted_and_22_refused(self):
        self.assertEqual(len(self.cases), 25)
        self.assertEqual(len(self.refused), 22)

    def test_every_quote_is_a_substring_of_its_cited_excerpt(self):
        report = deterministic(self.cases, self.refused)
        self.assertEqual(report["quotes"], 46)
        self.assertEqual(report["quote_faithfulness_rate"], 1.0)

    def test_every_letter_contains_every_quote_it_claims(self):
        self.assertEqual(deterministic(self.cases, self.refused)["letters_containing_every_quote"], 25)

    def test_no_clear_sensitive_value_in_any_letter_claim_or_prompt(self):
        self.assertEqual(deterministic(self.cases, self.refused)["leaking_drafts"], {})

    def test_refused_drafts_carry_no_letter(self):
        self.assertEqual(deterministic(self.cases, self.refused)["refused_with_a_letter"], 0)

    def test_the_deterministic_gates_pass_on_the_stored_run(self):
        report = run(EVIDENCE_DB, judge=False)
        self.assertTrue(report["passed"])
        self.assertIsNone(report["judge"])  # The judges did not run.


class JudgeContext(unittest.TestCase):
    def test_the_judge_sees_each_citation_id_with_its_label(self):
        from evals.drafting import judge_context
        from data_pipeline.drafting.excerpts import Excerpt

        excerpts = [Excerpt("E1", "doc-1", "complaint", "COMP-0000052 chunk 0 [0:125]", "I never got the goods.")]
        context = judge_context(excerpts)
        self.assertEqual(len(context), 1)
        self.assertIn("[E1]", context[0])
        self.assertIn("citation=COMP-0000052 chunk 0 [0:125]", context[0])
        self.assertIn("I never got the goods.", context[0])


class QualityJudgeInput(unittest.TestCase):
    def test_the_quality_judge_sees_the_record_fields_and_the_citation_ids(self):
        from evals.drafting import Case
        from data_pipeline.drafting.excerpts import Excerpt

        case = Case(
            dispute_id="DISP-1", reason_code="fraudulent_transaction", txn_id="TXN-9", amount="120.50",
            currency="INR", due_at="2026-12-20T00:00:00Z", letter="", claims=[],
            excerpts=[Excerpt("E1", "doc-1", "complaint", "COMP-0000052 chunk 0 [0:125]", "I never got the goods.")],
            prompt_input="Reason code: fraudulent_transaction",
        )
        text = case.judge_input()
        self.assertIn("amount 120.50 INR", text)
        self.assertIn("transaction TXN-9", text)
        self.assertIn("citation=COMP-0000052 chunk 0 [0:125]", text)


class SeededFailures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.refused = load_cases(EVIDENCE_DB)

    def test_a_fabricated_quote_is_not_faithful(self):
        case = self.cases[0]
        fabricated = {"label": case.claims[0]["label"], "quote": "The merchant admits the goods were never shipped."}
        self.assertFalse(quote_faithful(fabricated, case.excerpts))

    def test_a_quote_cited_to_the_wrong_excerpt_is_not_faithful(self):
        case = next((c for c in self.cases if len(c.excerpts) >= 2), None)
        if case is None:
            self.skipTest("no drafted case has two excerpts")
        first, second = case.excerpts[0], case.excerpts[1]
        quote = first.text.strip()[:60]
        if normalise_text(quote) in normalise_text(second.text):
            self.skipTest("the two excerpts share this text")
        misattributed = {"label": second.label, "quote": quote}
        self.assertFalse(quote_faithful(misattributed, case.excerpts))

    def test_a_card_number_in_a_letter_fails_the_leak_gate(self):
        case = self.cases[0]
        leaked = dataclasses.replace(case, letter=case.letter + f"\nCard: {CANARY_CARD}")
        report = deterministic([leaked] + self.cases[1:], self.refused)
        self.assertIn(case.dispute_id, report["leaking_drafts"])

    def test_a_card_number_in_a_claim_fails_the_leak_gate(self):
        case = self.cases[0]
        claims = [dict(c) for c in case.claims]
        claims[0]["quote"] = claims[0]["quote"] + f" {CANARY_CARD}"
        leaked = dataclasses.replace(case, claims=claims)
        report = deterministic([leaked] + self.cases[1:], self.refused)
        self.assertIn(case.dispute_id, report["leaking_drafts"])

    def test_a_refused_draft_with_a_letter_is_counted(self):
        refused = [{"dispute_id": "DISP-X", "status": "refused", "letter": "A letter that should not exist."}]
        self.assertEqual(deterministic([], refused)["refused_with_a_letter"], 1)

    def test_the_analyst_principal_is_not_a_merchant(self):
        self.assertEqual(ANALYST.role, "analyst")
        self.assertIsNone(ANALYST.merchant_id)


def normalise_text(text: str) -> str:
    from data_pipeline.drafting.validate import normalise

    return normalise(text)


if __name__ == "__main__":
    unittest.main()
