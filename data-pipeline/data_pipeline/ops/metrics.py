"""Operations metrics for the copilot dashboard. Aggregates only: no identifiers, no amounts per customer.

Definitions (all as of one reference time, by default the same as the dispute queue):
- alerts: transactions alerted under rules_v2 / model_v2; `alerts_last_7_days` counts those with a
  transaction time in the 7 days up to the reference time.
- case backlog: correlation cases with no analyst decision in case_decisions.
- open disputes: disputes with status open (the same set as the dispute queue).
- dispute win rate: won / (won + lost) over decided disputes. None until at least one is decided.
- deadlines at risk: open disputes that are overdue or due inside the priority window (the queue's flag).
- model cost: token totals from model_usage. Money cost is shown only when both price variables are set:
  LLM_PRICE_INPUT_PER_MTOK and LLM_PRICE_OUTPUT_PER_MTOK (USD per million tokens, from the provider's
  price list). Unset prices give cost None, never a guessed figure.

These are prototype definitions. Thresholds and the window are configured, not validated.
"""

import os
import sqlite3
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from ..drift.monitor import MODEL_VERSION, RULES_VERSION
from ..feedback.loop import current_budget
from ..gold.dispute_queue import at_risk_count, build_queue, default_as_of, open_readonly

ALERT_WINDOW_DAYS = 7
PRICE_INPUT_ENV = "LLM_PRICE_INPUT_PER_MTOK"
PRICE_OUTPUT_ENV = "LLM_PRICE_OUTPUT_PER_MTOK"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def _price(name: str) -> float | None:
    raw = os.environ.get(name)
    try:
        value = float(raw) if raw else None
    except ValueError:
        return None
    return value if value is not None and value >= 0 else None


def operations_metrics(database_path: Path, as_of=None) -> dict[str, Any]:
    connection = open_readonly(database_path)
    try:
        now = as_of.astimezone(timezone.utc) if as_of is not None else default_as_of(connection)
        now_text = now.strftime(TIME_FORMAT)
        window_start = (now - timedelta(days=ALERT_WINDOW_DAYS)).strftime(TIME_FORMAT)

        scored, alerts_total = connection.execute(
            """SELECT COUNT(*), COALESCE(SUM(s.alert), 0) FROM scores s
               WHERE s.rules_version = ? AND s.model_version = ?""",
            (RULES_VERSION, MODEL_VERSION),
        ).fetchone()
        alerts_recent = connection.execute(
            """SELECT COUNT(*) FROM scores s JOIN transactions t ON t.txn_id = s.txn_id
               WHERE s.rules_version = ? AND s.model_version = ? AND s.alert = 1
                 AND t.timestamp > ? AND t.timestamp <= ?""",
            (RULES_VERSION, MODEL_VERSION, window_start, now_text),
        ).fetchone()[0]

        active_budget = current_budget(connection)
        cases_total = connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0] \
            if _table_exists(connection, "cases") else 0
        cases_decided = connection.execute("SELECT COUNT(DISTINCT case_id) FROM case_decisions").fetchone()[0] \
            if _table_exists(connection, "case_decisions") else 0

        queue = build_queue(connection, as_of=now)
        outcomes = dict(connection.execute(
            "SELECT outcome, COUNT(*) FROM disputes WHERE outcome IS NOT NULL GROUP BY outcome"
        ).fetchall())
        won, lost = outcomes.get("won", 0), outcomes.get("lost", 0)

        usage = {"calls": 0, "ok_calls": 0, "input_tokens": 0, "output_tokens": 0}
        if _table_exists(connection, "model_usage"):
            row = connection.execute(
                """SELECT COUNT(*), COALESCE(SUM(status = 'ok'), 0),
                          COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0)
                   FROM model_usage"""
            ).fetchone()
            usage = {"calls": row[0], "ok_calls": row[1], "input_tokens": row[2], "output_tokens": row[3]}
    finally:
        connection.close()

    price_in, price_out = _price(PRICE_INPUT_ENV), _price(PRICE_OUTPUT_ENV)
    cost = None
    if price_in is not None and price_out is not None:
        cost = round(usage["input_tokens"] / 1_000_000 * price_in
                     + usage["output_tokens"] / 1_000_000 * price_out, 4)

    return {
        "as_of": now_text,
        "alerts": {"total": alerts_total, "last_7_days": alerts_recent, "scored": scored,
                   "alert_share": round(alerts_total / scored, 4) if scored else None,
                   "alert_budget_active": active_budget,
                   "alert_budget_note": "stored alerts were set at scoring time; the active budget applies to new ranking"},
        "cases": {"total": cases_total, "decided": cases_decided, "backlog": cases_total - cases_decided},
        "disputes": {
            "open": len(queue),
            "won": won, "lost": lost,
            "win_rate": round(won / (won + lost), 4) if won + lost else None,
            "deadlines_at_risk": at_risk_count(queue),
        },
        "model": {**usage, "cost_usd": cost,
                  "prices_configured": price_in is not None and price_out is not None},
    }
