"""Subnet-aware tokenisation tests (brief: Data Protection, device and network identifiers)."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.silver import tokenize
from data_pipeline.silver.tokenize import KEY_ENV, TokenKeyMissing, network_token, subnet_token, tokenise_rows

KEY = "unit-test-key-0123456789abcdef"


class SubnetTokens(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {KEY_ENV: KEY})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_addresses_in_the_same_slash_24_share_a_token(self):
        self.assertEqual(subnet_token("10.1.2.3"), subnet_token("10.1.2.200"))

    def test_addresses_in_different_slash_24_get_different_tokens(self):
        self.assertNotEqual(subnet_token("10.1.2.3"), subnet_token("10.1.3.1"))

    def test_token_is_keyed_so_a_different_key_gives_a_different_token(self):
        other = subnet_token("10.1.2.3", key=b"another-key-0123456789abcdef")
        self.assertNotEqual(subnet_token("10.1.2.3"), other)

    def test_token_has_the_expected_shape_and_never_contains_the_address(self):
        token = subnet_token("203.0.113.77")
        self.assertRegex(token, r"^IP-SUBNET-TOKEN-[0-9A-F]{8}$")
        self.assertNotIn("203", token)
        self.assertNotIn("113", token)

    def test_existing_subnet_token_passes_through(self):
        self.assertEqual(network_token("IP-SUBNET-TOKEN-00001"), "IP-SUBNET-TOKEN-00001")

    def test_non_address_is_refused_without_echoing_the_value(self):
        with self.assertRaises(ValueError) as caught:
            network_token("not-an-ip-999.888")
        self.assertNotIn("999.888", str(caught.exception))

    def test_out_of_range_octet_is_refused(self):
        with self.assertRaises(ValueError):
            subnet_token("10.1.2.300")

    def test_rows_are_copied_and_raw_addresses_removed(self):
        rows = [{"txn_id": "TXN-1", "ip": "10.1.2.3"}, {"txn_id": "TXN-2", "ip": "IP-SUBNET-TOKEN-00002"}]
        out = tokenise_rows(rows)
        self.assertEqual(rows[0]["ip"], "10.1.2.3")  # input untouched
        self.assertEqual(out[0]["ip"], subnet_token("10.1.2.3"))
        self.assertEqual(out[1]["ip"], "IP-SUBNET-TOKEN-00002")
        self.assertNotIn("10.1.2.3", repr(out))

    def test_ring_linkage_survives_tokenisation(self):
        # Two devices behind one /24 link through the same token, as the correlation step needs.
        out = tokenise_rows([{"ip": "192.168.7.10"}, {"ip": "192.168.7.99"}, {"ip": "192.168.8.10"}])
        self.assertEqual(out[0]["ip"], out[1]["ip"])
        self.assertNotEqual(out[0]["ip"], out[2]["ip"])


class KeyHandling(unittest.TestCase):
    def test_raw_address_without_key_is_refused(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(TokenKeyMissing):
                subnet_token("10.1.2.3")

    def test_short_key_is_refused(self):
        with mock.patch.dict(os.environ, {KEY_ENV: "short"}):
            with self.assertRaises(TokenKeyMissing):
                subnet_token("10.1.2.3")

    def test_existing_tokens_need_no_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(network_token("IP-SUBNET-TOKEN-00003"), "IP-SUBNET-TOKEN-00003")


if __name__ == "__main__":
    unittest.main()
