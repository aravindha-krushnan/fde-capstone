"""Gateway tools: device_history and merchant_profile (Requirement 1, R8).

Staff may read device history and any merchant profile. A merchant user may read only their own
merchant's profile, never device history, and never the fraud-score counts.
"""

import sqlite3
import unittest

from data_pipeline.gateway.gateway import GatewayDenied

from test_access_control import GatewayCase


def _device_for(db_path, txn_id):
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute("SELECT device_id FROM transactions WHERE txn_id = ?", (txn_id,)).fetchone()[0]
    finally:
        connection.close()


class DeviceHistoryTests(GatewayCase):
    def test_staff_sees_device_events_and_counts(self):
        device = _device_for(self.db, self.own_txn)
        result = self.call("analyst", "device_history", {"device_id": device})["result"]
        self.assertEqual(result["device_id"], device)
        self.assertGreaterEqual(result["txn_count"], 1)
        self.assertIsInstance(result["events"], list)
        self.assertTrue(result["events"], "seed device should have at least one device event")
        self.assertEqual(set(result["events"][0]), {"event_id", "timestamp", "event_type", "ip", "txn_id"})

    def test_merchant_user_is_refused(self):
        device = _device_for(self.db, self.own_txn)
        self.assert_denied("merchant", "device_history", {"device_id": device})

    def test_support_agent_is_refused(self):
        device = _device_for(self.db, self.own_txn)
        self.assert_denied("support", "device_history", {"device_id": device})

    def test_invalid_device_id_is_refused(self):
        for bad in ("", "x" * 129, 42, None):
            with self.subTest(bad=bad):
                with self.assertRaises(GatewayDenied):
                    self.call("analyst", "device_history", {"device_id": bad})

    def test_unknown_device_is_refused(self):
        self.assert_denied("analyst", "device_history", {"device_id": "DEV-DOES-NOT-EXIST"}, contains="unknown device")


class MerchantProfileTests(GatewayCase):
    def test_merchant_user_sees_own_profile_without_fraud_counts(self):
        result = self.call("merchant", "merchant_profile", {"merchant_id": self.own_merchant})["result"]
        self.assertEqual(result["merchant_id"], self.own_merchant)
        self.assertGreaterEqual(result["txn_count"], 1)
        self.assertIn("dispute_count", result)
        self.assertNotIn("high_score_count", result)

    def test_analyst_sees_fraud_counts(self):
        result = self.call("analyst", "merchant_profile", {"merchant_id": self.own_merchant})["result"]
        self.assertIn("high_score_count", result)

    def test_merchant_user_cannot_read_another_merchant_by_id(self):
        self.assert_denied("merchant", "merchant_profile", {"merchant_id": self.other_merchant},
                           contains="another merchant")

    def test_invalid_merchant_id_is_refused(self):
        for bad in ("", "M-", "M-20431; DROP TABLE x", None, 7):
            with self.subTest(bad=bad):
                with self.assertRaises(GatewayDenied):
                    self.call("analyst", "merchant_profile", {"merchant_id": bad})

    def test_unknown_merchant_is_refused(self):
        self.assert_denied("analyst", "merchant_profile", {"merchant_id": "M-999999999"}, contains="unknown merchant")


if __name__ == "__main__":
    unittest.main()
