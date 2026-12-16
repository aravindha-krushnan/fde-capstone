"""Masking gate tests (retrieval plan, Phase 1).

Each sensitive kind is seeded with a canary value. The canary must not survive masking, and
the leak check must report nothing afterwards. Ordinary text (amounts, dates, transaction IDs,
versions) must pass through unchanged.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.silver.masking import leak_findings, mask_text


class CanaryTests(unittest.TestCase):
    CANARIES = {
        "card_number": ("Card 4111 1111 1111 1111 was used.", "4111 1111 1111 1111", "[MASKED_PAN]"),
        "email": ("Contact asha.k@example.com for proof.", "asha.k@example.com", "[MASKED_EMAIL]"),
        "upi_handle": ("Paid to ravi.m@okaxis yesterday.", "ravi.m@okaxis", "[MASKED_UPI]"),
        "phone_number": ("Call 98765 43210 today.", "98765 43210", "[MASKED_PHONE]"),
        "phone_with_prefix": ("Mobile +91-9123456789 here.", "9123456789", "[MASKED_PHONE]"),
        "ifsc_code": ("Branch IFSC SBIN0001234 is wrong.", "SBIN0001234", "[MASKED_IFSC]"),
        "account_number": ("Refund to a/c no 123456789012.", "123456789012", "[MASKED_ACCOUNT]"),
        "ip_address": ("Login from 192.168.10.45 at night.", "192.168.10.45", "[MASKED_IP]"),
    }

    def test_each_canary_is_masked_and_not_echoed(self):
        for kind, (text, canary, placeholder) in self.CANARIES.items():
            with self.subTest(kind=kind):
                masked = mask_text(text)
                self.assertNotIn(canary, masked)
                self.assertIn(placeholder, masked)
                self.assertEqual(leak_findings(masked), [])

    def test_leak_findings_report_kinds_not_values(self):
        findings = leak_findings("raw 192.168.10.45 and 4111 1111 1111 1111")
        self.assertEqual(sorted(findings), ["card_number", "ip_address"])
        self.assertNotIn("192.168", " ".join(findings))


class NegativeTests(unittest.TestCase):
    ORDINARY = [
        "Amount 1000.00 on 2026-12-10 for TXN-0000131",
        "Software version 1.2.3 released",
        "Order 12345 shipped in 3 parcels",
        "Dispute DISP-0000001 due 2026-12-14T12:00:00Z",
    ]

    def test_ordinary_text_is_unchanged(self):
        for text in self.ORDINARY:
            with self.subTest(text=text):
                self.assertEqual(mask_text(text), text)
                self.assertEqual(leak_findings(text), [])

    def test_account_number_without_label_is_not_masked(self):
        # Documented limit: only numbers after an account label are masked.
        self.assertEqual(mask_text("Reference 123456789012"), "Reference 123456789012")


class IdempotenceTests(unittest.TestCase):
    def test_masking_twice_gives_the_same_text(self):
        text = "Call 98765 43210, mail a@b.co, card 4111111111111111, ip 10.0.0.9"
        once = mask_text(text)
        self.assertEqual(mask_text(once), once)


if __name__ == "__main__":
    unittest.main()
