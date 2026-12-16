"""Tests for alert correlation (correlation plan, Phases 1-7).

Unit tests use small fixed fixtures. Integration tests run on a temporary copy of the seed
database, so the real database is never changed by the tests.
"""

import shutil
import socket
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from data_pipeline.build import DATABASE_PATH
from data_pipeline.correlation.evaluate import evaluate_split, run_correlate, score_cases, select_policy
from data_pipeline.correlation.graph import Case, build_cases, case_id_for
from data_pipeline.correlation.models import CaseIn
from data_pipeline.correlation.policy import (
    CAP_GRID,
    ENTITY_TYPES,
    POLICY_PATH,
    Policy,
    candidates,
    load_alerts,
    load_links,
    load_ring_labels,
    verify_policy,
)
from data_pipeline.correlation.store import write_cases
from data_pipeline.scoring.rules import RULES_VERSION

MODEL_VERSION = "model_v2"
TYPES = {"e_card": "card", "e_dev": "device", "e_net": "network", "e_cust": "customer"}


def _policy(types=("device",), cap=43):
    return Policy(tuple(types), cap)


class CandidateTests(unittest.TestCase):
    def test_candidate_grid_is_every_nonempty_type_set_times_every_cap(self):
        grid = candidates()
        self.assertEqual(len(grid), (2 ** len(ENTITY_TYPES) - 1) * len(CAP_GRID))
        self.assertEqual(len(set(grid)), len(grid))
        self.assertEqual(grid, candidates())  # fixed order


class GraphTests(unittest.TestCase):
    def test_alerts_sharing_an_allowed_entity_form_one_case(self):
        entity_txns = {"D1": {"A", "B", "X"}, "D2": {"C", "D"}}
        types = {"D1": "device", "D2": "device"}
        cases = build_cases({"A", "B", "C", "D"}, _policy(), entity_txns, types)
        self.assertEqual(sorted(c.members for c in cases), [("A", "B"), ("C", "D")])
        ab = next(c for c in cases if c.members == ("A", "B"))
        self.assertEqual(ab.shared_entities, ("D1",))

    def test_chain_of_shared_entities_is_one_component(self):
        entity_txns = {"D1": {"A", "B"}, "D2": {"B", "C"}}
        types = {"D1": "device", "D2": "device"}
        cases = build_cases({"A", "B", "C"}, _policy(), entity_txns, types)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].members, ("A", "B", "C"))
        self.assertEqual(cases[0].shared_entities, ("D1", "D2"))

    def test_fanout_above_cap_is_ignored(self):
        entity_txns = {"N1": {"A", "B", "C", "X"}}
        types = {"N1": "network"}
        self.assertEqual(build_cases({"A", "B", "C"}, _policy(("network",), cap=3), entity_txns, types), [])
        self.assertEqual(len(build_cases({"A", "B", "C"}, _policy(("network",), cap=4), entity_txns, types)), 1)

    def test_disallowed_entity_type_adds_no_edges(self):
        entity_txns = {"C1": {"A", "B"}}
        types = {"C1": "customer"}
        self.assertEqual(build_cases({"A", "B"}, _policy(("device",)), entity_txns, types), [])

    def test_singletons_are_not_cases(self):
        entity_txns = {"D1": {"A", "X"}}
        types = {"D1": "device"}
        self.assertEqual(build_cases({"A"}, _policy(), entity_txns, types), [])

    def test_input_order_does_not_change_the_cases(self):
        entity_txns = {"D1": {"A", "B"}, "D2": {"B", "C"}, "D3": {"E", "F"}}
        types = {k: "device" for k in entity_txns}
        forward = build_cases(["A", "B", "C", "E", "F"], _policy(), entity_txns, types)
        backward = build_cases(["F", "E", "C", "B", "A"], _policy(), entity_txns, types)
        self.assertEqual(forward, backward)

    def test_case_id_is_deterministic_and_depends_on_members_and_policy(self):
        a = case_id_for(["A", "B"], _policy())
        self.assertEqual(a, case_id_for(["B", "A"], _policy()))
        self.assertNotEqual(a, case_id_for(["A", "C"], _policy()))
        self.assertNotEqual(a, case_id_for(["A", "B"], _policy(cap=5)))


class CaseMetricTests(unittest.TestCase):
    rings = {"A": "RING-001", "B": "RING-001", "C": "RING-002", "D": "RING-002", "E": "RING-001", "F": None}

    def _case(self, *members):
        return Case("CASE-0000000000000000", tuple(members), ("D1",))

    def test_pure_mixed_and_non_ring_cases_are_counted_separately(self):
        cases = [self._case("A", "B"), self._case("A", "C"), self._case("F", "E"), self._case("F", "D")]
        m = score_cases(cases, self.rings, ["A", "B", "C", "D", "E", "F"], ["RING-001", "RING-002"])
        self.assertEqual(m["pure_ring_cases"], 1)  # A,B
        # A,C (two rings); F,E and F,D (a ring member plus a non-ring member) are mixed too.
        self.assertEqual(m["mixed_cases"], 3)
        self.assertEqual(m["non_ring_cases"], 0)
        self.assertEqual(m["cases"], 4)

    def test_non_ring_case_is_counted(self):
        m = score_cases([self._case("F", "X")], self.rings, ["F", "X"], ["RING-001"])
        self.assertEqual(m["non_ring_cases"], 1)

    def test_recall_and_recovery_per_ring(self):
        cases = [self._case("A", "B"), self._case("C", "D")]
        m = score_cases(cases, self.rings, ["A", "B", "C", "D", "E"], ["RING-001", "RING-002"])
        self.assertEqual(m["rings"]["RING-001"], {"alerted_members": 3, "in_pure_case": 2, "recovered": True})
        self.assertEqual(m["rings"]["RING-002"], {"alerted_members": 2, "in_pure_case": 2, "recovered": True})
        self.assertEqual(m["ring_recall_pure"], round(4 / 5, 4))
        self.assertTrue(m["eligible"])

    def test_missing_ring_makes_candidate_ineligible(self):
        m = score_cases([self._case("A", "B")], self.rings, ["A", "B", "C", "D"], ["RING-001", "RING-002"])
        self.assertFalse(m["eligible"])
        self.assertFalse(m["rings"]["RING-002"]["recovered"])


class CaseModelTests(unittest.TestCase):
    def _valid(self, **overrides):
        from datetime import datetime, timezone

        row = {
            "case_id": "CASE-0123456789ABCDEF",
            "run_id": "corr-test",
            "policy_version": "links_v1",
            "rules_version": "rules_v2",
            "model_version": "model_v2",
            "members": ["TXN-0000001", "TXN-0000002"],
            "shared_entities": ["DEVICE-TOKEN-0000001"],
            "created_at": datetime(2026, 12, 16, tzinfo=timezone.utc),
        }
        row.update(overrides)
        return row

    def test_valid_case_is_accepted(self):
        self.assertEqual(CaseIn(**self._valid()).storage_row()["member_count"], 2)

    def test_single_member_is_refused(self):
        with self.assertRaises(ValidationError):
            CaseIn(**self._valid(members=["TXN-0000001"]))

    def test_case_without_shared_entity_is_refused(self):
        with self.assertRaises(ValidationError):
            CaseIn(**self._valid(shared_entities=[]))

    def test_raw_account_number_is_refused_and_not_echoed(self):
        raw = "4111111111111111"
        with self.assertRaises(ValidationError) as caught:
            CaseIn(**self._valid(shared_entities=[raw]))
        self.assertNotIn(raw, str(caught.exception))

    def test_raw_ip_address_is_refused(self):
        with self.assertRaises(ValidationError):
            CaseIn(**self._valid(shared_entities=["10.0.0.1"]))


class _DatabaseCopy(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.db = self.temp / "copilot.sqlite3"
        shutil.copy(DATABASE_PATH, self.db)

    def tearDown(self):
        shutil.rmtree(self.temp)

    def _clear_cases(self):
        connection = sqlite3.connect(self.db)
        connection.executescript("DROP TABLE IF EXISTS case_members; DROP TABLE IF EXISTS cases;")
        connection.commit()
        connection.close()


class StoreTests(_DatabaseCopy):
    def _cases(self):
        entity_txns, types = load_links(self.db)
        alerts = load_alerts(self.db, RULES_VERSION, MODEL_VERSION)
        return build_cases(alerts, _policy(), entity_txns, types)

    def test_write_then_replay_writes_nothing_new(self):
        self._clear_cases()
        cases = self._cases()
        kwargs = dict(policy_version="links_v1", rules_version=RULES_VERSION, model_version=MODEL_VERSION)
        first = write_cases(self.db, cases, **kwargs)
        second = write_cases(self.db, cases, **kwargs)
        self.assertEqual(first["cases_written"], len(cases))
        self.assertEqual(second["cases_written"], 0)
        self.assertEqual(second["members_written"], 0)

    def test_invalid_case_writes_nothing(self):
        self._clear_cases()
        good = Case("CASE-AAAAAAAAAAAAAAAA", ("TXN-0000001", "TXN-0000002"), ("DEVICE-TOKEN-0000001",))
        bad = Case("CASE-BBBBBBBBBBBBBBBB", ("TXN-0000003",), ("DEVICE-TOKEN-0000001",))  # one member
        with self.assertRaises(ValidationError):
            write_cases(self.db, [good, bad], policy_version="links_v1", rules_version=RULES_VERSION, model_version=MODEL_VERSION)
        connection = sqlite3.connect(self.db)
        try:
            count = connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        except sqlite3.OperationalError:
            count = 0
        finally:
            connection.close()
        self.assertEqual(count, 0)

    def test_stored_members_are_unique_per_case(self):
        self._clear_cases()
        write_cases(self.db, self._cases(), policy_version="links_v1", rules_version=RULES_VERSION, model_version=MODEL_VERSION)
        connection = sqlite3.connect(self.db)
        try:
            dupes = connection.execute(
                "SELECT COUNT(*) FROM (SELECT case_id, txn_id FROM case_members GROUP BY 1,2 HAVING COUNT(*) > 1)"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(dupes, 0)


class LeakageAndIndependenceTests(_DatabaseCopy):
    def test_cases_do_not_depend_on_ring_or_fraud_labels(self):
        entity_txns, types = load_links(self.db)
        alerts = load_alerts(self.db, RULES_VERSION, MODEL_VERSION)
        before = build_cases(alerts, _policy(), entity_txns, types)
        connection = sqlite3.connect(self.db)
        connection.execute("UPDATE transactions SET gt_ring_id = NULL, gt_fraud = 0")
        connection.commit()
        connection.close()
        entity_txns, types = load_links(self.db)
        after = build_cases(load_alerts(self.db, RULES_VERSION, MODEL_VERSION), _policy(), entity_txns, types)
        self.assertEqual(before, after)

    def test_selection_and_correlation_run_with_sockets_disabled(self):
        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted during correlation")

        self._clear_cases()
        with mock.patch.object(socket.socket, "connect", refuse), \
             mock.patch.object(socket, "create_connection", refuse), \
             mock.patch.object(socket, "getaddrinfo", refuse):
            selection = select_policy(self.db)
            result = run_correlate(self.db)
        self.assertEqual(selection["selected"], read_selected())
        self.assertGreater(result["cases"], 0)


def read_selected():
    import json

    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))["selected"]


class PolicyAndEvaluationTests(unittest.TestCase):
    def test_frozen_policy_verifies(self):
        self.assertEqual(verify_policy(DATABASE_PATH), [])

    def test_selection_uses_training_rings_only(self):
        document = select_policy(DATABASE_PATH)
        self.assertEqual(document["training_rings"], ["RING-001", "RING-002", "RING-003"])
        self.assertEqual(document["selected"], read_selected())

    def test_test_split_is_refused(self):
        with self.assertRaises(ValueError):
            evaluate_split("test", DATABASE_PATH)

    def test_evaluation_reads_only_the_requested_split(self):
        result = evaluate_split("validation", DATABASE_PATH)
        self.assertEqual(result["split"], "validation")
        self.assertGreater(result["alerts"], 0)
        self.assertEqual(result["metrics"]["cases"], result["metrics"]["pure_ring_cases"] + result["metrics"]["mixed_cases"] + result["metrics"]["non_ring_cases"])


if __name__ == "__main__":
    unittest.main()
