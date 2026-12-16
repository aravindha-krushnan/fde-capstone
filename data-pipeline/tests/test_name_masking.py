"""Customer-name masking (W1, Phase 2): rules, tokens, refusals and the name-revision seed.

Canary names are seeded into the text. A canary must not survive masking, and the leak check
must report nothing afterwards. The canary "Qorvelle Testcanary" is not in the synthetic pool,
so it is caught only by the greeting and sign-off rules.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "data-pipeline"
sys.path.insert(0, str(PIPELINE))

from data_pipeline.bronze.readers import read_complaints
from data_pipeline.silver.masking import leak_findings, mask_names, mask_text
from data_pipeline.silver.names import KNOWN_FULL_NAMES, NAME_TOKEN_PREFIX, name_token
from data_pipeline.silver.tokenize import KEY_ENV, TokenKeyMissing

KEY = "k" * 32
KEY_BYTES = KEY.encode("utf-8")
CANARY = "Qorvelle Testcanary"
SEED_V4 = ROOT / "seed_data" / "seed-small-evidence-v4"
SEED_BASE = ROOT / "seed_data" / "seed-small"


def _keyed():
    return mock.patch.dict(os.environ, {KEY_ENV: KEY})


class GreetingTests(unittest.TestCase):
    def test_greeting_name_is_replaced_with_a_neutral_greeting(self):
        with _keyed():
            masked = mask_text("Dear Asha,\n\nI am asking about my payment.")
        self.assertEqual(masked, "Dear Customer,\n\nI am asking about my payment.")
        self.assertNotIn("Asha", masked)

    def test_greeting_for_a_canary_outside_the_pool_is_masked(self):
        with _keyed():
            masked = mask_text(f"Dear Qorvelle,\n\nBody text.")
        self.assertNotIn("Qorvelle", masked)
        self.assertEqual(leak_findings(masked), [])

    def test_non_name_greeting_is_unchanged(self):
        for text in ("Dear Customer,\n\nBody.", "Dear Sir or Madam,\n\nBody.", "Dear Customer Support,\n\nBody."):
            with self.subTest(text=text):
                self.assertEqual(mask_names(text), text)


class SignoffTests(unittest.TestCase):
    def test_signoff_name_is_tokenised(self):
        with _keyed():
            masked = mask_text("Thanks.\n\nRegards,\nAsha Iyer\n")
        token = name_token("Asha Iyer", KEY_BYTES)
        self.assertIn(f"Regards,\n{token}", masked)
        self.assertNotIn("Asha Iyer", masked)

    def test_signoff_for_a_canary_outside_the_pool_is_tokenised(self):
        with _keyed():
            masked = mask_text(f"Body.\n\nRegards,\n{CANARY}\n")
        self.assertNotIn(CANARY, masked)
        self.assertIn(name_token(CANARY, KEY_BYTES), masked)
        self.assertEqual(leak_findings(masked), [])

    def test_non_name_signoff_is_unchanged(self):
        for text in (
            "Regards,\nCustomer Support\n",
            "Thanks,\nRefund Team\n",
            "Thank you,\nSupport\n",
        ):
            with self.subTest(text=text):
                self.assertEqual(mask_names(text), text)


class KnownNameTests(unittest.TestCase):
    def test_full_name_in_prose_is_tokenised(self):
        with _keyed():
            masked = mask_text("Please call Asha Iyer about the refund.")
        self.assertIn(name_token("Asha Iyer", KEY_BYTES), masked)
        self.assertNotIn("Asha Iyer", masked)

    def test_first_name_alone_in_prose_is_not_tokenised(self):
        text = "Asha asked for a refund last week."
        self.assertEqual(mask_names(text), text)

    def test_tokens_are_consistent_and_distinct(self):
        self.assertEqual(name_token("Asha Iyer", KEY_BYTES), name_token("asha   IYER", KEY_BYTES))
        self.assertNotEqual(name_token("Asha Iyer", KEY_BYTES), name_token("Asha Menon", KEY_BYTES))
        self.assertTrue(name_token("Asha Iyer", KEY_BYTES).startswith(NAME_TOKEN_PREFIX))

    def test_same_name_gets_the_same_token_in_two_texts(self):
        with _keyed():
            first = mask_text("Regards,\nAsha Iyer")
            second = mask_text("Please call Asha Iyer.")
        token = name_token("Asha Iyer", KEY_BYTES)
        self.assertIn(token, first)
        self.assertIn(token, second)


class NegativeTests(unittest.TestCase):
    def test_ordinary_text_is_unchanged(self):
        text = "Transaction TXN-0000001 amount 1250.00 on 2026-11-14 was disputed."
        with _keyed():
            self.assertEqual(mask_text(text), text)

    def test_pool_size_is_as_expected(self):
        self.assertEqual(len(KNOWN_FULL_NAMES), 30 * 30)


class LeakFindingTests(unittest.TestCase):
    def test_unmasked_greeting_name_is_reported_as_customer_name(self):
        self.assertIn("customer_name", leak_findings("Dear Asha,\n\nBody."))

    def test_unmasked_signoff_name_is_reported_as_customer_name(self):
        self.assertIn("customer_name", leak_findings(f"Body.\n\nRegards,\n{CANARY}"))

    def test_unmasked_known_full_name_is_reported_as_customer_name(self):
        self.assertIn("customer_name", leak_findings("Call Asha Iyer today."))

    def test_masked_text_has_no_customer_name_finding(self):
        with _keyed():
            masked = mask_text("Dear Asha,\n\nCall Asha Iyer. Regards,\nAsha Iyer")
        self.assertNotIn("customer_name", leak_findings(masked))

    def test_findings_never_contain_the_name(self):
        for finding in leak_findings(f"Dear Asha,\nRegards,\n{CANARY}\nAsha Iyer"):
            self.assertNotIn("Asha", finding)
            self.assertNotIn("Qorvelle", finding)


class KeyRefusalTests(unittest.TestCase):
    def test_name_without_key_is_refused_and_not_echoed(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(TokenKeyMissing) as context:
                mask_text("Regards,\nAsha Iyer")
        self.assertNotIn("Asha", str(context.exception))

    def test_text_without_names_needs_no_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(mask_text("No names here."), "No names here.")


@unittest.skipUnless(SEED_BASE.is_dir(), "seed files are local-only and not provisioned")
class SeedWithoutNamesTests(unittest.TestCase):
    def test_base_seed_complaints_are_unchanged_by_name_rules(self):
        for path in sorted((SEED_BASE / "source" / "complaints").iterdir()):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertEqual(mask_names(text), text)


@unittest.skipUnless(SEED_V4.is_dir(), "seed files are local-only and not provisioned")
class NameRevisionSeedTests(unittest.TestCase):
    def test_every_complaint_body_is_free_of_names_after_masking(self):
        # The body is the field silver stores (body_masked). The EML From header is not stored.
        records = read_complaints(SEED_V4 / "source" / "complaints")
        self.assertEqual(len(records), 100)
        with _keyed():
            for record in records:
                with self.subTest(complaint=record["complaint_id"]):
                    masked = mask_text(record["body"])
                    self.assertNotIn(CANARY, masked)
                    self.assertNotIn("Qorvelle", masked)
                    self.assertNotIn("customer_name", leak_findings(masked))
                    self.assertIn("Dear Customer,", masked)
                    self.assertIn(NAME_TOKEN_PREFIX, masked)

    def test_stored_record_does_not_carry_the_from_header(self):
        # The body keeps its greeting and sign-off (masked on storage). The From header and its
        # address are not read into the record at all.
        records = read_complaints(SEED_V4 / "source" / "complaints")
        canary_record = next(r for r in records if r["complaint_id"] == "COMP-0000001")
        self.assertNotIn("from", canary_record)
        self.assertNotIn("<customer-", " ".join(str(value) for value in canary_record.values()))

    def test_canary_token_is_stable_across_masking_runs(self):
        records = read_complaints(SEED_V4 / "source" / "complaints")
        body = next(r for r in records if r["complaint_id"] == "COMP-0000001")["body"]
        with _keyed():
            self.assertEqual(mask_text(body), mask_text(body))
            self.assertIn(name_token(CANARY, KEY_BYTES), mask_text(body))


if __name__ == "__main__":
    unittest.main()
