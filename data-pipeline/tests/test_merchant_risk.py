"""Merchant risk monitoring tests (Requirement 2): refund and chargeback anomaly signals.

The seed has about 10 transactions per merchant, so it cannot show a detection (0 of 100 merchants are
evaluable). Detection is therefore tested on planted data in a temporary copy of the seed. The seed
run only checks coverage, the not-measured declines and that the output carries no identifiers.
"""

import math
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import GatewayDenied, handle
from data_pipeline.merchant_risk.monitor import (
    ALPHA,
    MIN_EVENTS,
    MIN_TRIALS,
    assess_merchants,
    assess_rate,
    poisson_tail,
)

AS_OF = "2026-12-14T12:00:00Z"  # The dataset's as_of metadata: the monitor's reference time.
ANALYST = "risk.analyst"
SUPPORT = "risk.support"
MERCHANT = "risk.merchant"
SPIKE = "M-99001"    # Planted: refunds and chargebacks triple in the current window.
STEADY = "M-99002"   # Planted: the same rates in both windows.


def _copy_seed() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    store.grant_principal(path, ANALYST, "analyst")
    store.grant_principal(path, SUPPORT, "support_agent")
    store.grant_principal(path, MERCHANT, "merchant_user", merchant_id=SPIKE)
    return path


def _insert_txn(connection, idx: int, ts: str, kind: str, merchant: str) -> str:
    txn_id = f"TXN-PLANT{idx:05d}"
    connection.execute(
        """
        INSERT INTO transactions (txn_id, timestamp, amount, currency, payment_method, card_token, bin, last4,
            customer_id, merchant_id, device_id, ip, fraud_score, reason_codes, gt_fraud, gt_ring_id,
            source_transaction_type, source_system, idempotency_key)
        VALUES (?, ?, '100.00', 'INR', 'card', ?, 'SYN001', '0000', ?, ?, ?, ?, NULL, '[]', 0, NULL, ?, 'test', ?)
        """,
        (txn_id, ts, f"CARD-TOKEN-P{idx}", f"CUST-P{idx}", merchant, f"DEVICE-TOKEN-P{idx}",
         "IP-SUBNET-TOKEN-P", kind, txn_id),
    )
    return txn_id


def _plant(path: Path, alerts_in_spike_window: bool) -> None:
    """Spike merchant: baseline 40 purchases and 1 refund; window 14 purchases and 6 refunds, 3 disputes.
    Steady merchant: the same 10% refund rate in both windows, no disputes."""
    connection = sqlite3.connect(path)
    try:
        idx = 0
        base_ts = "2026-11-20T10:00:00Z"   # Inside the baseline (2026-11-09 .. 2026-12-07).
        win_ts = "2026-12-10T10:00:00Z"    # Inside the current window (2026-12-07 .. 2026-12-14).
        spike_purchases_window = []
        for _ in range(40):
            idx += 1
            _insert_txn(connection, idx, base_ts, "PURCHASE", SPIKE)
        idx += 1
        _insert_txn(connection, idx, base_ts, "REFUND", SPIKE)
        for _ in range(14):
            idx += 1
            spike_purchases_window.append(_insert_txn(connection, idx, win_ts, "PURCHASE", SPIKE))
        for _ in range(6):
            idx += 1
            _insert_txn(connection, idx, win_ts, "REFUND", SPIKE)
        for n, txn in enumerate(spike_purchases_window[:3]):
            connection.execute(
                """
                INSERT INTO disputes (dispute_id, txn_id, reason_code, received_at, due_at, evidence_refs,
                    status, outcome, source_system)
                VALUES (?, ?, 'goods_not_received', ?, '2026-12-20T00:00:00Z', '[]', 'open', NULL, 'test')
                """,
                (f"DISP-{9100 + n}", txn, "2026-12-10T12:00:00Z"),
            )
        if alerts_in_spike_window:
            for txn in spike_purchases_window:
                connection.execute(
                    """
                    INSERT INTO scores (txn_id, run_id, rules_version, model_version, score, alert, reason_codes, scored_at)
                    VALUES (?, 'test', 'rules_v2', 'model_v2', 0.9, 1, '["DEVICE_SHARED_BY_CARDS"]', ?)
                    """,
                    (txn, win_ts),
                )
        for _ in range(40):
            idx += 1
            _insert_txn(connection, idx, base_ts, "PURCHASE", STEADY)
        for _ in range(4):
            idx += 1
            _insert_txn(connection, idx, base_ts, "REFUND", STEADY)
        for _ in range(16):
            idx += 1
            _insert_txn(connection, idx, win_ts, "PURCHASE", STEADY)
        for _ in range(2):
            idx += 1
            _insert_txn(connection, idx, win_ts, "REFUND", STEADY)
        connection.commit()
    finally:
        connection.close()


def _merchant(report: dict, merchant_id: str) -> dict:
    return next(m for m in report["merchants"] if m["merchant_id"] == merchant_id)


def _metric(entry: dict, name: str) -> dict:
    return next(m for m in entry["metrics"] if m["metric"] == name)


class StatisticsTests(unittest.TestCase):
    def test_poisson_tail_matches_known_values(self):
        self.assertAlmostEqual(poisson_tail(3, 1.0), 1 - math.exp(-1) * (1 + 1 + 0.5), places=9)
        self.assertEqual(poisson_tail(0, 5.0), 1.0)
        self.assertEqual(poisson_tail(2, 0.0), 0.0)

    def test_insufficient_volume_is_not_a_flag(self):
        result = assess_rate("refund_rate", events=5, exposure=MIN_TRIALS - 1, base_events=0, base_exposure=100)
        self.assertEqual(result["status"], "insufficient_volume")

    def test_too_few_events_is_not_a_flag_even_at_a_big_ratio(self):
        result = assess_rate("refund_rate", events=MIN_EVENTS - 1, exposure=20, base_events=0, base_exposure=100)
        self.assertEqual(result["status"], "normal")

    def test_a_tripled_rate_with_enough_events_is_flagged(self):
        result = assess_rate("refund_rate", events=6, exposure=20, base_events=1, base_exposure=40)
        self.assertEqual(result["status"], "flagged")
        self.assertLess(result["p_value"], ALPHA)

    def test_an_equal_rate_is_normal(self):
        result = assess_rate("refund_rate", events=2, exposure=20, base_events=4, base_exposure=40)
        self.assertEqual(result["status"], "normal")


class PlantedSpikes(unittest.TestCase):
    def test_refund_and_chargeback_spike_is_flagged_as_an_operational_or_abuse_review_without_alerts(self):
        db = _copy_seed()
        _plant(db, alerts_in_spike_window=False)
        spike = _merchant(assess_merchants(db, as_of=AS_OF), SPIKE)
        self.assertEqual(_metric(spike, "refund_rate")["status"], "flagged")
        self.assertEqual(_metric(spike, "chargeback_rate")["status"], "flagged")
        self.assertEqual(spike["signal"], "operational_or_abuse_review")

    def test_the_same_spike_with_alerts_on_its_transactions_is_fraud_linked(self):
        db = _copy_seed()
        _plant(db, alerts_in_spike_window=True)
        spike = _merchant(assess_merchants(db, as_of=AS_OF), SPIKE)
        self.assertGreaterEqual(spike["alert_share"], 0.25)
        self.assertEqual(spike["signal"], "fraud_linked")

    def test_a_steady_merchant_is_not_flagged(self):
        db = _copy_seed()
        _plant(db, alerts_in_spike_window=False)
        steady = _merchant(assess_merchants(db, as_of=AS_OF), STEADY)
        self.assertIsNone(steady["signal"])
        self.assertTrue(steady["evaluable"])
        self.assertTrue(all(m["status"] == "normal" for m in steady["metrics"]))

    def test_windows_exclude_transactions_outside_the_baseline(self):
        db = _copy_seed()
        connection = sqlite3.connect(db)
        try:
            # Before the baseline starts (2026-11-09T12:00Z): must not count anywhere.
            _insert_txn(connection, 77001, "2026-10-01T10:00:00Z", "REFUND", SPIKE)
            connection.commit()
        finally:
            connection.close()
        # The only transaction is outside both windows, so the merchant has no activity to report.
        report = assess_merchants(db, as_of=AS_OF, merchant_id=SPIKE)
        self.assertEqual(report["merchants"], [])


class SeedRun(unittest.TestCase):
    def test_seed_coverage_is_reported_honestly_and_declines_are_not_measured(self):
        report = assess_merchants(DATABASE_PATH, as_of=AS_OF)
        self.assertEqual(report["coverage"]["merchants"], 100)
        self.assertEqual(report["coverage"]["evaluable"], 0)
        self.assertIn("decline_rate", report["not_measured"])
        self.assertTrue(all(m["signal"] is None for m in report["merchants"]))

    def test_output_carries_no_customer_device_ip_or_card_values(self):
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            sensitive = [r[0] for r in connection.execute(
                "SELECT DISTINCT customer_id FROM transactions UNION SELECT DISTINCT card_token FROM transactions "
                "UNION SELECT DISTINCT ip FROM transactions LIMIT 500")]
        finally:
            connection.close()
        dumped = repr(assess_merchants(DATABASE_PATH, as_of=AS_OF))
        self.assertEqual([v for v in sensitive if v in dumped], [])


class GatewayTool(unittest.TestCase):
    def setUp(self):
        self.db = _copy_seed()
        _plant(self.db, alerts_in_spike_window=False)

    def test_staff_get_signals_and_the_flagged_list(self):
        session = store.open_session(self.db, ANALYST)
        result = handle(self.db, session, "merchant_risk", {})["result"]
        flagged = {m["merchant_id"] for m in result["merchants"]}
        self.assertIn(SPIKE, flagged)
        self.assertNotIn(STEADY, flagged)

    def test_merchant_users_and_support_agents_are_refused(self):
        for principal in (MERCHANT, SUPPORT):
            session = store.open_session(self.db, principal)
            with self.assertRaises(GatewayDenied):
                handle(self.db, session, "merchant_risk", {})

    def test_an_invalid_merchant_id_is_refused(self):
        session = store.open_session(self.db, ANALYST)
        with self.assertRaises(GatewayDenied):
            handle(self.db, session, "merchant_risk", {"merchant_id": "M-1; DROP"})

    def test_a_merchant_with_no_activity_returns_an_empty_list_not_a_denial(self):
        session = store.open_session(self.db, ANALYST)
        result = handle(self.db, session, "merchant_risk", {"merchant_id": "M-88888"})["result"]
        self.assertEqual(result["merchants"], [])


if __name__ == "__main__":
    unittest.main()
