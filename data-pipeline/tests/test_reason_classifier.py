"""Reason-code classifier tests (brief: classify chargeback reason codes).

Unit tests use synthetic text. Integration tests run through the gateway and chat on a copy of the
evidence-v2 database; they are skipped when that local artifact is absent.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.api import chat
from data_pipeline.drafting.reason_classifier import classify, classify_dispute
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import GatewayDenied, handle
from data_pipeline.search.authz import Principal

V2 = Path(__file__).resolve().parents[2] / "database" / "copilot-evidence-v2.sqlite3"


class ClassifyRules(unittest.TestCase):
    def test_single_clear_cue_gives_its_code(self):
        result = classify(["The parcel was never arrived at the address."])
        self.assertEqual(result["reason_code"], "goods_not_received")
        self.assertIn("never arrived", result["matched_cues"])

    def test_authorisation_wording_gives_fraudulent_transaction(self):
        result = classify(["I did not authorize this purchase and do not recognize it."])
        self.assertEqual(result["reason_code"], "fraudulent_transaction")

    def test_duplicate_wording_gives_duplicate_processing(self):
        result = classify(["I was charged twice for one order."])
        self.assertEqual(result["reason_code"], "duplicate_processing")

    def test_no_cue_is_unclassified_not_guessed(self):
        result = classify(["The weather was pleasant and the shop was open."])
        self.assertEqual(result["reason_code"], "unclassified")
        self.assertEqual(result["matched_cues"], [])

    def test_tie_between_codes_is_unclassified(self):
        result = classify(["not received and also charged twice"])
        self.assertEqual(result["reason_code"], "unclassified")

    def test_empty_evidence_is_unclassified(self):
        self.assertEqual(classify([])["reason_code"], "unclassified")


@unittest.skipUnless(V2.exists(), "evidence-v2 database not built locally")
class ClassifierThroughGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = Path(tempfile.mkdtemp())
        cls.db = temp / "v2.sqlite3"
        shutil.copy(V2, cls.db)
        c = sqlite3.connect(cls.db)
        cls.dispute, cls.merchant = c.execute(
            "SELECT d.dispute_id, t.merchant_id FROM disputes d JOIN transactions t ON t.txn_id = d.txn_id "
            "WHERE d.dispute_id IN (SELECT dispute_id FROM search_docs WHERE dispute_id IS NOT NULL) "
            "ORDER BY d.dispute_id LIMIT 1").fetchone()
        cls.other = c.execute("SELECT merchant_id FROM transactions WHERE merchant_id != ? LIMIT 1",
                              (cls.merchant,)).fetchone()[0]
        c.close()
        store.grant_principal(cls.db, "analyst.ravi", "analyst")
        store.grant_principal(cls.db, "merchant.own", "merchant_user", cls.merchant)
        store.grant_principal(cls.db, "merchant.other", "merchant_user", cls.other)
        cls.analyst = store.open_session(cls.db, "analyst.ravi")
        cls.own = store.open_session(cls.db, "merchant.own")
        cls.other_session = store.open_session(cls.db, "merchant.other")

    def test_analyst_gets_suggestion_with_recorded_code_and_no_text(self):
        result = handle(self.db, self.analyst, "classify_dispute", {"dispute_id": self.dispute})["result"]
        self.assertEqual(result["dispute_id"], self.dispute)
        self.assertIn("suggested_reason_code", result)
        self.assertIsInstance(result["agrees"], bool)
        self.assertNotIn("text", result)

    def test_merchant_user_cannot_classify_another_merchants_dispute(self):
        with self.assertRaises(GatewayDenied):
            handle(self.db, self.other_session, "classify_dispute", {"dispute_id": self.dispute})

    def test_chat_routes_reason_code_questions(self):
        reply = chat.respond(self.db, self.analyst, f"What reason code does {self.dispute} look like?")
        self.assertEqual(reply["intent"], "classify")
        self.assertIn(self.dispute, reply["reply"])


if __name__ == "__main__":
    unittest.main()
