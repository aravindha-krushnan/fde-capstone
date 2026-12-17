"""Operations dashboard metrics and model usage metering. No network: the model client is replaced by a fake."""

import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from data_pipeline.drafting.llm import LLMUnavailable, call_model, record_usage  # noqa: E402
from data_pipeline.gateway import store  # noqa: E402
from data_pipeline.gateway.gateway import GatewayDenied, handle  # noqa: E402
from data_pipeline.ops.metrics import PRICE_INPUT_ENV, PRICE_OUTPUT_ENV, operations_metrics  # noqa: E402
from seed_copy import seed_copy  # noqa: E402

AS_OF = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
NO_PRICES = {k: v for k, v in os.environ.items() if k not in (PRICE_INPUT_ENV, PRICE_OUTPUT_ENV)}


class OperationsMetrics(unittest.TestCase):
    def setUp(self):
        self.db = seed_copy()

    def _count(self, sql, params=()):
        c = sqlite3.connect(self.db)
        try:
            return c.execute(sql, params).fetchone()[0]
        finally:
            c.close()

    def test_alert_counts_match_the_scores_table(self):
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        expected_total = self._count("SELECT COALESCE(SUM(alert), 0) FROM scores WHERE rules_version = 'rules_v2'")
        self.assertEqual(report["alerts"]["total"], expected_total)
        self.assertEqual(report["alerts"]["scored"], self._count("SELECT COUNT(*) FROM scores WHERE rules_version = 'rules_v2'"))
        self.assertLessEqual(report["alerts"]["last_7_days"], report["alerts"]["total"])

    def test_dispute_win_rate_is_won_over_decided(self):
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        won = self._count("SELECT COUNT(*) FROM disputes WHERE outcome = 'won'")
        lost = self._count("SELECT COUNT(*) FROM disputes WHERE outcome = 'lost'")
        expected = round(won / (won + lost), 4) if won + lost else None
        self.assertEqual(report["disputes"]["win_rate"], expected)
        self.assertEqual(report["disputes"]["won"], won)
        self.assertEqual(report["disputes"]["lost"], lost)

    def test_open_disputes_and_deadlines_at_risk_are_consistent(self):
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        self.assertEqual(report["disputes"]["open"], self._count("SELECT COUNT(*) FROM disputes WHERE status = 'open'"))
        self.assertLessEqual(report["disputes"]["deadlines_at_risk"], report["disputes"]["open"])

    def test_case_backlog_is_cases_without_a_decision(self):
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        cases = report["cases"]
        self.assertEqual(cases["backlog"], cases["total"] - cases["decided"])

    def test_cost_is_none_when_prices_are_not_set(self):
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        self.assertIsNone(report["model"]["cost_usd"])
        self.assertFalse(report["model"]["prices_configured"])

    def test_cost_uses_configured_prices_per_million_tokens(self):
        record_usage(self.db, "test-model", "ok", 1_000_000, 500_000)
        env = dict(NO_PRICES, **{PRICE_INPUT_ENV: "2.00", PRICE_OUTPUT_ENV: "8.00"})
        with mock.patch.dict(os.environ, env, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        self.assertEqual(report["model"]["input_tokens"], 1_000_000)
        self.assertEqual(report["model"]["output_tokens"], 500_000)
        self.assertEqual(report["model"]["cost_usd"], 2.0 + 4.0)

    def test_an_unparseable_price_is_treated_as_unset(self):
        env = dict(NO_PRICES, **{PRICE_INPUT_ENV: "two dollars", PRICE_OUTPUT_ENV: "8"})
        with mock.patch.dict(os.environ, env, clear=True):
            report = operations_metrics(self.db, as_of=AS_OF)
        self.assertIsNone(report["model"]["cost_usd"])


class ModelUsageMetering(unittest.TestCase):
    def setUp(self):
        self.db = seed_copy()

    def _usage_rows(self):
        c = sqlite3.connect(self.db)
        try:
            exists = c.execute("SELECT 1 FROM sqlite_master WHERE name = 'model_usage'").fetchone()
            if not exists:
                return []
            return c.execute("SELECT model, status, input_tokens, output_tokens FROM model_usage").fetchall()
        finally:
            c.close()

    def test_a_successful_call_records_tokens_and_returns_the_text(self):
        response = mock.Mock(output_text='{"claims": []}', usage=mock.Mock(input_tokens=120, output_tokens=30))
        client = mock.Mock()
        client.responses.create.return_value = response
        with mock.patch("openai.OpenAI", return_value=client):
            text = call_model("instructions", "input", model="test-model", database_path=self.db)
        self.assertEqual(text, '{"claims": []}')
        self.assertEqual(self._usage_rows(), [("test-model", "ok", 120, 30)])

    def test_a_failed_call_records_the_error_class_only(self):
        client = mock.Mock()
        client.responses.create.side_effect = TimeoutError("secret prompt text must not be stored")
        with mock.patch("openai.OpenAI", return_value=client):
            with self.assertRaises(LLMUnavailable) as raised:
                call_model("instructions", "input", model="test-model", database_path=self.db)
        self.assertEqual(str(raised.exception), "TimeoutError")
        self.assertEqual(self._usage_rows(), [("test-model", "TimeoutError", None, None)])

    def test_a_call_without_a_database_records_nothing(self):
        response = mock.Mock(output_text="{}", usage=None)
        client = mock.Mock()
        client.responses.create.return_value = response
        with mock.patch("openai.OpenAI", return_value=client):
            call_model("instructions", "input", model="test-model")
        self.assertEqual(self._usage_rows(), [])

    def test_a_failure_to_record_never_fails_the_call(self):
        missing_folder = Path(tempfile.mkdtemp()) / "no-such-folder" / "copilot.sqlite3"
        record_usage(missing_folder, "test-model", "ok", 1, 1)  # must not raise


class OpsMetricsGateway(unittest.TestCase):
    def setUp(self):
        self.db = seed_copy()
        store.grant_principal(self.db, "ops.analyst", "analyst")
        store.grant_principal(self.db, "ops.merchant", "merchant_user", merchant_id="M-20054")

    def test_staff_can_read_the_aggregates(self):
        session = store.open_session(self.db, "ops.analyst")
        with mock.patch.dict(os.environ, NO_PRICES, clear=True):
            result = handle(self.db, session, "ops_metrics", {})["result"]
        self.assertEqual(set(result), {"as_of", "alerts", "cases", "disputes", "model"})

    def test_merchant_users_are_refused(self):
        session = store.open_session(self.db, "ops.merchant")
        with self.assertRaises(GatewayDenied):
            handle(self.db, session, "ops_metrics", {})


if __name__ == "__main__":
    unittest.main()
