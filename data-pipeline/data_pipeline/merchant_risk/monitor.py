"""Merchant risk monitoring: anomaly signals on refund and chargeback rates (brief, Requirement 2).

For each merchant, the current window (WINDOW_DAYS ending at as_of) is compared with the baseline
window (BASELINE_DAYS immediately before it):

- Refund rate:     refund transactions / all transactions in the window.
- Chargeback rate: disputes received in the window / all transactions in the window.

A rate is flagged when all of these hold:
1. The window has at least MIN_TRIALS transactions, and the baseline at least MIN_BASELINE_TRIALS.
2. At least MIN_EVENTS events occurred in the window.
3. The current rate is at least RATIO_THRESHOLD times the baseline rate.
4. The Poisson tail probability of the observed count, given the baseline rate applied to the window's
   exposure, is below ALPHA.

Decline rate is NOT measured. The transaction data has no decline or authorisation status, so no
decline figure is produced or implied.

The output is a signal for an analyst, not a verdict. A flagged merchant with a high share of
fraud-alerted transactions is marked fraud_linked. A flagged merchant without that is marked
operational_or_abuse_review: the data cannot separate an operational problem from abuse.

All thresholds are configured prototype settings, not validated values.
"""

import math
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..gateway import store
from ..timeutils import iso_utc, parse_utc

WINDOW_DAYS = 7
BASELINE_DAYS = 28
MIN_TRIALS = 10              # Configured: transactions needed in the current window.
MIN_BASELINE_TRIALS = 20     # Configured: transactions needed in the baseline.
MIN_EVENTS = 3               # Configured: refunds or disputes needed in the window.
RATIO_THRESHOLD = 2.0        # Configured: current rate must be at least this multiple of the baseline.
ALPHA = 0.01                 # Configured: Poisson tail probability cut-off.
FRAUD_LINK_SHARE = 0.25      # Configured: share of window transactions with an alert that makes a flag fraud-linked.
REFUND_TYPE = "REFUND"


def poisson_tail(k: int, lam: float) -> float:
    """P(X >= k) for X ~ Poisson(lam). Returns 1.0 for k <= 0."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    # Sum the upper tail directly, so very small probabilities do not round to zero prematurely.
    term = math.exp(-lam) * lam ** k / math.factorial(k)
    total = 0.0
    i = k
    while True:
        total += term
        i += 1
        term *= lam / i
        if term < 1e-15 * max(total, 1e-300) or i > k + 100_000:
            break
    return min(total, 1.0)


def assess_rate(name: str, events: int, exposure: int, base_events: int, base_exposure: int) -> dict[str, Any]:
    """Flag one rate against its baseline. See the module docstring for the four conditions."""
    if exposure < MIN_TRIALS or base_exposure < MIN_BASELINE_TRIALS:
        return {"metric": name, "status": "insufficient_volume", "events": events, "exposure": exposure}
    rate = events / exposure
    base_rate = base_events / base_exposure
    p_value = poisson_tail(events, base_rate * exposure)
    flagged = (events >= MIN_EVENTS and p_value < ALPHA
               and rate >= RATIO_THRESHOLD * base_rate and rate > base_rate)
    return {
        "metric": name, "status": "flagged" if flagged else "normal",
        "events": events, "exposure": exposure, "rate": round(rate, 4),
        "baseline_rate": round(base_rate, 4), "p_value": p_value,
    }


def _window_bounds(as_of) -> dict[str, str]:
    end = as_of
    start = end - timedelta(days=WINDOW_DAYS)
    base_start = start - timedelta(days=BASELINE_DAYS)
    return {"base_start": iso_utc(base_start), "start": iso_utc(start), "end": iso_utc(end)}


def _as_of(connection: sqlite3.Connection, as_of: str | None):
    if as_of is not None:
        return parse_utc(as_of)
    from ..gold.dispute_queue import default_as_of  # Same reference time as the dispute queue.

    return default_as_of(connection)


def assess_merchants(database_path: Path, as_of: str | None = None, merchant_id: str | None = None) -> dict[str, Any]:
    """Refund and chargeback signals for every merchant, or for one merchant."""
    connection = store.connect(database_path)
    try:
        bounds = _window_bounds(_as_of(connection, as_of))
        params = (bounds["base_start"], bounds["end"])
        txns = connection.execute(
            """
            SELECT merchant_id, source_transaction_type AS kind, timestamp FROM transactions
            WHERE timestamp >= ? AND timestamp < ? {scope}
            """.format(scope="AND merchant_id = ?" if merchant_id else ""),
            (*params, *([merchant_id] if merchant_id else [])),
        ).fetchall()
        disputes = connection.execute(
            """
            SELECT t.merchant_id, d.received_at AS at FROM disputes d JOIN transactions t ON t.txn_id = d.txn_id
            WHERE d.received_at >= ? AND d.received_at < ? {scope}
            """.format(scope="AND t.merchant_id = ?" if merchant_id else ""),
            (*params, *([merchant_id] if merchant_id else [])),
        ).fetchall()
        alerts = connection.execute(
            """
            SELECT DISTINCT t.merchant_id, t.txn_id FROM transactions t JOIN scores s ON s.txn_id = t.txn_id
            WHERE s.alert = 1 AND t.timestamp >= ? AND t.timestamp < ? {scope}
            """.format(scope="AND t.merchant_id = ?" if merchant_id else ""),
            (bounds["start"], bounds["end"], *([merchant_id] if merchant_id else [])),
        ).fetchall()
    finally:
        connection.close()

    counts: dict[str, dict[str, dict[str, int]]] = {}

    def bucket(merchant: str) -> dict[str, dict[str, int]]:
        return counts.setdefault(merchant, {
            "cur": {"txns": 0, "refunds": 0, "disputes": 0, "alerts": 0},
            "base": {"txns": 0, "refunds": 0, "disputes": 0, "alerts": 0},
        })

    for row in txns:
        window = "cur" if row["timestamp"] >= bounds["start"] else "base"
        b = bucket(row["merchant_id"])[window]
        b["txns"] += 1
        if row["kind"] == REFUND_TYPE:
            b["refunds"] += 1
    for row in disputes:
        window = "cur" if row["at"] >= bounds["start"] else "base"
        bucket(row["merchant_id"])[window]["disputes"] += 1
    for row in alerts:
        bucket(row["merchant_id"])["cur"]["alerts"] += 1

    merchants = [assess_one(m, c, bounds) for m, c in sorted(counts.items())]
    return {
        "as_of": bounds["end"],
        "window_days": WINDOW_DAYS,
        "baseline_days": BASELINE_DAYS,
        "not_measured": ["decline_rate"],
        "coverage": {
            "merchants": len(merchants),
            "evaluable": sum(1 for m in merchants if m["evaluable"]),
            "flagged": sum(1 for m in merchants if m["signal"] is not None),
        },
        "merchants": merchants,
    }


def assess_one(merchant_id: str, c: dict[str, dict[str, int]], bounds: dict[str, str]) -> dict[str, Any]:
    cur, base = c["cur"], c["base"]
    refund = assess_rate("refund_rate", cur["refunds"], cur["txns"], base["refunds"], base["txns"])
    chargeback = assess_rate("chargeback_rate", cur["disputes"], cur["txns"], base["disputes"], base["txns"])
    flagged = [m for m in (refund, chargeback) if m["status"] == "flagged"]
    evaluable = any(m["status"] != "insufficient_volume" for m in (refund, chargeback))
    alert_share = round(cur["alerts"] / cur["txns"], 4) if cur["txns"] else 0.0
    if not flagged:
        signal = None
    elif alert_share >= FRAUD_LINK_SHARE:
        signal = "fraud_linked"
    else:
        signal = "operational_or_abuse_review"
    return {
        "merchant_id": merchant_id,
        "window": {"start": bounds["start"], "end": bounds["end"]},
        "current": cur,
        "baseline": base,
        "alert_share": alert_share,
        "metrics": [refund, chargeback],
        "evaluable": evaluable,
        "signal": signal,
    }
