"""Model drift monitoring tests (Requirement 2): precision and recall of model_v2 against a frozen reference.

Each test that changes data runs on a temporary copy of the seed. The frozen reference is read from
database/ml, and its checksum is checked. Tests that need a reference they can alter use a temporary
directory with a copy of it.
"""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.build import DATABASE_PATH
from data_pipeline.drift import monitor
from data_pipeline.drift.monitor import (
    MIN_ALERTS,
    MIN_POSITIVES,
    DriftError,
    assess,
    check,
    compute_reference,
    freeze_reference,
    list_alerts,
    load_reference,
    monitored_ids,
    wilson_interval,
)
from data_pipeline.gateway import store
from data_pipeline.gateway.gateway import GatewayDenied, handle

AS_OF = "2026-12-14T12:00:00Z"
LATEST_START = "2026-12-07T12:00:00Z"
ANALYST = "drift.analyst"
SUPPORT = "drift.support"
MERCHANT = "drift.merchant"
ML_DIR = monitor.ML_DIR


def _copy_seed() -> Path:
    path = Path(tempfile.mkdtemp()) / "copilot.sqlite3"
    shutil.copy(DATABASE_PATH, path)
    store.grant_principal(path, ANALYST, "analyst")
    store.grant_principal(path, SUPPORT, "support_agent")
    store.grant_principal(path, MERCHANT, "merchant_user", merchant_id="M-20054")
    return path


def _labelled_in_latest_window(db: Path, want_fraud: int) -> list[str]:
    monitored = monitored_ids()
    connection = sqlite3.connect(db)
    try:
        rows = connection.execute(
            """
            SELECT txn_id FROM transactions
            WHERE gt_fraud = ? AND timestamp >= ? AND timestamp < ?
            """,
            (want_fraud, LATEST_START, AS_OF),
        ).fetchall()
    finally:
        connection.close()
    return [r[0] for r in rows if r[0] in monitored]


def _set_alerts(db: Path, txn_ids: list[str], value: int) -> None:
    connection = sqlite3.connect(db)
    try:
        connection.executemany(
            "UPDATE scores SET alert = ? WHERE txn_id = ? AND rules_version = 'rules_v2' AND model_version = 'model_v2'",
            [(value, t) for t in txn_ids],
        )
        connection.commit()
    finally:
        connection.close()


class Statistics(unittest.TestCase):
    def test_wilson_interval_matches_a_known_value(self):
        low, high = wilson_interval(5, 10)
        self.assertAlmostEqual(low, 0.2366, places=3)
        self.assertAlmostEqual(high, 0.7634, places=3)

    def test_wilson_interval_with_no_trials_is_the_whole_range(self):
        self.assertEqual(wilson_interval(0, 0), (0.0, 1.0))

    def test_wilson_bounds_stay_inside_zero_and_one(self):
        self.assertEqual(wilson_interval(0, 10)[0], 0.0)
        self.assertEqual(wilson_interval(10, 10)[1], 1.0)


class FrozenReference(unittest.TestCase):
    def test_the_frozen_reference_matches_a_fresh_computation(self):
        frozen = load_reference()
        fresh = compute_reference(DATABASE_PATH)
        self.assertEqual(frozen, fresh)

    def test_the_reference_is_the_validation_split_only(self):
        frozen = load_reference()
        self.assertEqual(frozen["reference_set"], "validation")
        self.assertEqual(frozen["rows"], 200)
        self.assertEqual((frozen["precision"], frozen["recall"]), (0.898, 0.7333))

    def test_monitored_rows_exclude_training_rows(self):
        split = json.loads((ML_DIR / "split_v1.json").read_text(encoding="utf-8"))["assignments"]
        monitored = monitored_ids()
        self.assertEqual(len(monitored), 400)
        self.assertTrue(all(split[t] != "train" for t in monitored))

    def test_freeze_writes_once_and_refuses_to_overwrite(self):
        out = Path(tempfile.mkdtemp())
        freeze_reference(DATABASE_PATH, out_dir=out)
        with self.assertRaises(DriftError):
            freeze_reference(DATABASE_PATH, out_dir=out)

    def test_an_altered_reference_is_refused(self):
        out = Path(tempfile.mkdtemp())
        freeze_reference(DATABASE_PATH, out_dir=out)
        target = out / "drift_reference_v1.json"
        target.write_bytes(target.read_bytes().replace(b'"precision": 0.898', b'"precision": 0.99'))
        with self.assertRaises(DriftError):
            load_reference(out_dir=out)

    def test_a_missing_reference_is_refused(self):
        with self.assertRaises(DriftError):
            load_reference(out_dir=Path(tempfile.mkdtemp()))


class SeedWindows(unittest.TestCase):
    def test_the_seed_latest_window_is_ok_and_the_headline_is_ok(self):
        result = assess(DATABASE_PATH, load_reference(), AS_OF, monitored=monitored_ids())
        self.assertEqual(result["headline"], "ok")
        self.assertEqual(result["windows"][0]["status"], "ok")

    def test_the_only_degraded_seed_window_is_one_week_of_low_precision(self):
        # A real finding on the seed: the week of 2026-11-23 has precision 0.73 on 26 alerts.
        result = assess(DATABASE_PATH, load_reference(), AS_OF, monitored=monitored_ids())
        degraded = [(w["window_start"][:10], m) for w in result["windows"]
                    for m, j in w["judgement"].items() if j == "degraded"]
        self.assertEqual(degraded, [("2026-11-23", "precision")])

    def test_the_oldest_seed_window_has_too_few_rows_to_judge(self):
        result = assess(DATABASE_PATH, load_reference(), AS_OF, monitored=monitored_ids())
        oldest = result["windows"][-1]
        self.assertEqual(oldest["status"], "insufficient_volume")
        self.assertEqual(oldest["judgement"], {"precision": "insufficient_volume", "recall": "insufficient_volume"})

    def test_a_window_below_the_minimum_is_never_judged_degraded(self):
        self.assertEqual(MIN_ALERTS, 20)
        self.assertEqual(MIN_POSITIVES, 20)
        result = assess(DATABASE_PATH, load_reference(), AS_OF, monitored=monitored_ids())
        for window in result["windows"]:
            if window["alerts"] < MIN_ALERTS:
                self.assertNotEqual(window["judgement"]["precision"], "degraded")
            if window["positives"] < MIN_POSITIVES:
                self.assertNotEqual(window["judgement"]["recall"], "degraded")


class PlantedDegradation(unittest.TestCase):
    def setUp(self):
        self.db = _copy_seed()
        self.reference = load_reference()

    def test_a_false_positive_surge_in_the_latest_week_is_a_precision_alert(self):
        # Simulates a bad release that starts alerting on good transactions in the latest week.
        _set_alerts(self.db, _labelled_in_latest_window(self.db, 0), 1)
        result = assess(self.db, self.reference, AS_OF, monitored=monitored_ids())
        self.assertEqual(result["windows"][0]["judgement"]["precision"], "degraded")
        self.assertEqual(result["headline"], "alert")

    def test_missed_frauds_in_the_latest_week_is_a_recall_alert(self):
        _set_alerts(self.db, _labelled_in_latest_window(self.db, 1), 0)
        result = assess(self.db, self.reference, AS_OF, monitored=monitored_ids())
        self.assertEqual(result["windows"][0]["judgement"]["recall"], "degraded")
        self.assertEqual(result["headline"], "alert")

    def test_check_records_each_degraded_metric_once_and_replays_write_nothing(self):
        _set_alerts(self.db, _labelled_in_latest_window(self.db, 0), 1)
        first = check(self.db, out_dir=ML_DIR, as_of=AS_OF)
        self.assertTrue(any(a["metric"] == "precision" for a in first["alerts_recorded"]))
        again = check(self.db, out_dir=ML_DIR, as_of=AS_OF)
        self.assertEqual(again["alerts_recorded"], [])
        alerts = list_alerts(self.db)
        keys = [(a["window_end"], a["metric"]) for a in alerts]
        self.assertEqual(len(keys), len(set(keys)))

    def test_check_writes_only_the_alert_table(self):
        _set_alerts(self.db, _labelled_in_latest_window(self.db, 0), 1)

        def counts():
            connection = sqlite3.connect(self.db)
            try:
                return tuple(connection.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                             for t in ("transactions", "disputes", "cases", "scores"))
            finally:
                connection.close()

        before = counts()
        check(self.db, out_dir=ML_DIR, as_of=AS_OF)
        self.assertEqual(counts(), before)

    def test_a_degradation_in_an_older_window_is_still_recorded(self):
        # The seed's degraded window runs 2026-11-23 to 2026-11-30 (window_end 2026-11-30). It is not the
        # latest week, and its precision degradation must still be recorded.
        result = check(self.db, out_dir=ML_DIR, as_of=AS_OF)
        self.assertIn("2026-11-30T12:00:00Z", {a["window_end"] for a in list_alerts(self.db)})
        self.assertTrue(any(a["window_end"] == "2026-11-30T12:00:00Z" for a in result["alerts_recorded"]))


class GatewayTool(unittest.TestCase):
    def setUp(self):
        self.db = _copy_seed()

    def test_staff_can_run_the_drift_check(self):
        session = store.open_session(self.db, ANALYST)
        result = handle(self.db, session, "model_drift", {})["result"]
        self.assertIn(result["headline"], ("ok", "alert", "insufficient_volume"))
        self.assertEqual(result["model_version"], "model_v2")

    def test_merchant_users_and_support_agents_are_refused(self):
        for principal in (MERCHANT, SUPPORT):
            session = store.open_session(self.db, principal)
            with self.assertRaises(GatewayDenied):
                handle(self.db, session, "model_drift", {})


if __name__ == "__main__":
    unittest.main()
