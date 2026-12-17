import copy
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_copy import seed_copy  # noqa: E402
from data_pipeline.scoring.features import (
    FEATURE_NAMES,
    FORBIDDEN_SOURCE_COLUMNS,
    SOURCE_COLUMNS,
    build_feature_table,
    build_features,
    check_feature_names,
    check_source_columns,
    load_records,
)


def _record(txn_id, timestamp, **overrides):
    base = {
        "txn_id": txn_id,
        "timestamp": timestamp,
        "amount": "100.00",
        "payment_method": "card",
        "customer_id": "CUST-1",
        "card_token": "CARD-1",
        "device_id": "DEV-1",
        "ip": "IP-1",
    }
    base.update(overrides)
    return base


class LeakageGuardTests(unittest.TestCase):
    def test_feature_names_contain_no_forbidden_source(self):
        check_feature_names(FEATURE_NAMES)  # must not raise

    def test_label_and_output_columns_are_never_read(self):
        for column in ("gt_fraud", "gt_ring_id", "fraud_score", "reason_codes", "idempotency_key"):
            self.assertIn(column, FORBIDDEN_SOURCE_COLUMNS)
            self.assertNotIn(column, SOURCE_COLUMNS)
        check_source_columns(SOURCE_COLUMNS)  # must not raise

    def test_guard_refuses_a_label_feature(self):
        with self.assertRaises(ValueError):
            check_feature_names(["amount", "gt_fraud_last_hour"])

    def test_guard_refuses_a_label_source_column(self):
        with self.assertRaises(ValueError):
            check_source_columns(["amount", "gt_fraud"])

    def test_labels_in_records_do_not_change_features(self):
        records = [
            _record("TXN-1", "2026-12-01T10:00:00Z"),
            _record("TXN-2", "2026-12-01T10:20:00Z", amount="900.00"),
            _record("TXN-3", "2026-12-01T11:30:00Z", device_id="DEV-9"),
        ]
        with_labels = copy.deepcopy(records)
        for i, r in enumerate(with_labels):
            r["gt_fraud"] = i % 2
            r["gt_ring_id"] = "RING-001" if i else None
        without = build_features(records).as_dict()
        flipped = copy.deepcopy(with_labels)
        for r in flipped:
            r["gt_fraud"] = 1 - r["gt_fraud"]
        self.assertEqual(build_features(with_labels).as_dict(), without)
        self.assertEqual(build_features(flipped).as_dict(), without)


class NoLookAheadTests(unittest.TestCase):
    def test_adding_a_later_transaction_does_not_change_earlier_features(self):
        base = [
            _record("TXN-1", "2026-12-01T10:00:00Z"),
            _record("TXN-2", "2026-12-01T10:30:00Z"),
        ]
        before = build_features(base).as_dict()
        later = base + [_record("TXN-3", "2026-12-01T10:45:00Z", ip="IP-1", device_id="DEV-1")]
        after = build_features(later).as_dict()
        for txn_id in ("TXN-1", "TXN-2"):
            self.assertEqual(before[txn_id], after[txn_id], txn_id)

    def test_input_order_does_not_change_features(self):
        records = [
            _record("TXN-1", "2026-12-01T10:00:00Z"),
            _record("TXN-2", "2026-12-01T10:30:00Z", card_token="CARD-2"),
            _record("TXN-3", "2026-12-01T12:00:00Z"),
        ]
        self.assertEqual(
            build_features(records).as_dict(),
            build_features(list(reversed(records))).as_dict(),
        )


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            _record("TXN-1", "2026-12-01T10:00:00Z", card_token="CARD-1", device_id="DEV-1", ip="IP-1"),
            _record("TXN-2", "2026-12-01T10:30:00Z", card_token="CARD-1", device_id="DEV-1", ip="IP-1"),
            _record("TXN-3", "2026-12-01T12:30:00Z", card_token="CARD-1", device_id="DEV-1", ip="IP-1"),
        ]
        self.features = build_features(self.records).as_dict()

    def test_card_count_in_last_hour_excludes_the_current_row(self):
        self.assertEqual(self.features["TXN-1"]["card_txns_prior_1h"], 0)
        self.assertEqual(self.features["TXN-2"]["card_txns_prior_1h"], 1)
        # 10:30 is 2h before 12:30, so it has left the one-hour window.
        self.assertEqual(self.features["TXN-3"]["card_txns_prior_1h"], 0)

    def test_all_time_counts_keep_growing(self):
        self.assertEqual(self.features["TXN-3"]["card_txns_prior_all"], 2)
        self.assertEqual(self.features["TXN-3"]["customer_txns_prior_all"], 2)

    def test_distinct_cards_on_a_device_in_the_last_day(self):
        records = [
            _record("TXN-1", "2026-12-01T10:00:00Z", card_token="CARD-1", device_id="DEV-X"),
            _record("TXN-2", "2026-12-01T11:00:00Z", card_token="CARD-2", device_id="DEV-X"),
            _record("TXN-3", "2026-12-01T12:00:00Z", card_token="CARD-3", device_id="DEV-X"),
        ]
        features = build_features(records).as_dict()
        self.assertEqual(features["TXN-1"]["device_cards_prior_24h"], 0)
        self.assertEqual(features["TXN-3"]["device_cards_prior_24h"], 2)

    def test_day_window_drops_old_events(self):
        records = [
            _record("TXN-1", "2026-12-01T10:00:00Z", card_token="CARD-1", ip="IP-Z"),
            _record("TXN-2", "2026-12-02T10:00:01Z", card_token="CARD-2", ip="IP-Z"),
        ]
        features = build_features(records).as_dict()
        self.assertEqual(features["TXN-2"]["ip_cards_prior_24h"], 0)
        self.assertEqual(features["TXN-2"]["ip_txns_prior_24h"], 0)

    def test_amount_relative_to_customer_history(self):
        records = [
            _record("TXN-1", "2026-12-01T10:00:00Z", amount="100.00"),
            _record("TXN-2", "2026-12-01T11:00:00Z", amount="100.00"),
            _record("TXN-3", "2026-12-01T12:00:00Z", amount="1000.00"),
        ]
        features = build_features(records).as_dict()
        self.assertEqual(features["TXN-1"]["has_customer_history"], 0.0)
        self.assertEqual(features["TXN-1"]["amount_vs_customer_median_log"], 0.0)
        self.assertAlmostEqual(features["TXN-3"]["amount_vs_customer_median_log"], math.log(10))

    def test_payment_method_is_one_hot(self):
        records = [_record("TXN-1", "2026-12-01T10:00:00Z", payment_method="upi")]
        values = build_features(records).as_dict()["TXN-1"]
        self.assertEqual(
            [values["pm_card"], values["pm_netbanking"], values["pm_upi"], values["pm_wallet"]],
            [0.0, 0.0, 1.0, 0.0],
        )

    def test_unknown_payment_method_is_refused(self):
        records = [_record("TXN-1", "2026-12-01T10:00:00Z", payment_method="cheque")]
        with self.assertRaises(ValueError):
            build_features(records)

    def test_non_positive_amount_is_refused(self):
        records = [_record("TXN-1", "2026-12-01T10:00:00Z", amount="0")]
        with self.assertRaises(ValueError):
            build_features(records)


class SeedFeatureTests(unittest.TestCase):
    def test_seed_features_are_complete_and_finite(self):
        table = build_feature_table(seed_copy())
        self.assertEqual(len(table.txn_ids), 1000)
        self.assertEqual(len(set(table.txn_ids)), 1000)
        self.assertEqual(table.names, FEATURE_NAMES)
        for values in table.rows:
            self.assertEqual(len(values), len(FEATURE_NAMES))
            self.assertTrue(all(math.isfinite(v) for v in values))

    def test_seed_features_are_reproducible(self):
        first = build_feature_table(DATABASE_PATH)
        second = build_feature_table(DATABASE_PATH)
        self.assertEqual(first.rows, second.rows)

    def test_load_records_reads_only_source_columns(self):
        records = load_records(DATABASE_PATH)
        self.assertEqual(set(records[0]), set(SOURCE_COLUMNS))


if __name__ == "__main__":
    unittest.main()
