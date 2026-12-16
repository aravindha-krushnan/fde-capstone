"""Opaque hex identifiers are not card or phone numbers (masking gate, teardown fix).

Chat idempotency keys are "chat-" + uuid4().hex, and hashes are SHA-256 hex. Their digit runs
match the card and phone shapes, so the leak gate used to fail at random. The identifiers used
here are deterministic (uuid5, sha256 of fixed text), so the check is reproducible.
"""

import hashlib
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.silver.masking import leak_findings, mask_text


class OpaqueIdentifierTests(unittest.TestCase):
    def test_uuid_hex_chat_keys_are_not_flagged(self):
        flagged = [
            i for i in range(20000)
            if leak_findings("chat-" + uuid.uuid5(uuid.NAMESPACE_URL, str(i)).hex)
        ]
        self.assertEqual(flagged, [])

    def test_sha256_digests_are_not_flagged(self):
        flagged = [
            i for i in range(5000)
            if leak_findings(hashlib.sha256(f"document {i}".encode()).hexdigest())
        ]
        self.assertEqual(flagged, [])

    def test_identifier_is_left_unchanged_by_masking(self):
        key = "chat-" + uuid.uuid5(uuid.NAMESPACE_URL, "1234").hex
        self.assertEqual(mask_text(f"key {key} accepted"), f"key {key} accepted")


class RealValuesStillFlaggedTests(unittest.TestCase):
    def test_bare_card_number_is_flagged_and_masked(self):
        self.assertIn("card_number", leak_findings("raw 4111111111111111"))
        self.assertIn("[MASKED_PAN]", mask_text("raw 4111111111111111"))

    def test_card_number_in_prose_is_flagged_and_masked(self):
        text = "Card 4111 1111 1111 1111 was used."
        self.assertIn("card_number", leak_findings(text))
        self.assertNotIn("4111", mask_text(text))

    def test_card_number_glued_to_a_non_hex_word_is_flagged(self):
        # "card" has non-hex letters, so the token is not an opaque identifier.
        self.assertIn("card_number", leak_findings("card4111111111111111"))

    def test_phone_number_is_flagged_and_masked(self):
        text = "Call 9876543210 today."
        self.assertIn("phone_number", leak_findings(text))
        self.assertNotIn("9876543210", mask_text(text))

    def test_card_number_next_to_a_hex_looking_word_with_space_is_flagged(self):
        self.assertIn("card_number", leak_findings("ref beef 4111 1111 1111 1111"))


if __name__ == "__main__":
    unittest.main()
