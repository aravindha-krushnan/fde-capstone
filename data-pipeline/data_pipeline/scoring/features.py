"""Model features for fraud scoring (scoring plan, Phase 2). Version: features_v1.

What a feature may use:
- Columns from silver that exist at payment time: timestamp, amount, payment method,
  and the pseudonymous keys card_token, customer_id, device_id and ip.
- Counts and amounts from EARLIER transactions only. "Earlier" means earlier in the
  sort order (timestamp, txn_id) of the rows processed so far, so a feature never
  looks at a later transaction.

What a feature must never use: the labels (gt_fraud, gt_ring_id), txn_id as a value,
card_token as a value (it is a grouping key only), and the scoring outputs
(fraud_score, reason_codes). The SQL below does not select the label columns at all,
and the names checked by check_feature_names() are the only ones the model sees.

Live events have no labels. They are featurised the same way, so they can be scored.
"""

import math
import sqlite3
from bisect import insort
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..build import DATABASE_PATH
from ..timeutils import parse_utc

FEATURES_VERSION = "features_v1"

# Columns read from silver. Labels and scoring outputs are deliberately absent.
SOURCE_COLUMNS = (
    "txn_id",
    "timestamp",
    "amount",
    "payment_method",
    "customer_id",
    "card_token",
    "device_id",
    "ip",
)

# Any feature name or source column with one of these fragments is refused.
FORBIDDEN_FEATURE_TOKENS = (
    "gt_fraud",
    "gt_ring",
    "label",
    "txn_id",
    "card_token",
    "fraud_score",
    "reason_code",
    "idempotency",
)

# Exact column names that must never be read into a feature.
FORBIDDEN_SOURCE_COLUMNS = frozenset(
    {"gt_fraud", "gt_ring_id", "fraud_score", "reason_codes", "idempotency_key"}
)

PAYMENT_METHODS = ("card", "netbanking", "upi", "wallet")

FEATURE_NAMES = (
    "log_amount",
    "has_customer_history",
    "amount_vs_customer_median_log",
    "pm_card",
    "pm_netbanking",
    "pm_upi",
    "pm_wallet",
    "hour_utc_scaled",
    "is_night_utc",
    "card_txns_prior_1h",
    "card_txns_prior_all",
    "customer_txns_prior_all",
    "device_cards_prior_24h",
    "ip_cards_prior_24h",
    "ip_txns_prior_24h",
)

ONE_HOUR = 3600
ONE_DAY = 86400


def check_feature_names(names: Iterable[str]) -> None:
    """Refuse any feature whose name points at a label, an ID or a scoring output."""
    for name in names:
        lowered = name.lower()
        for token in FORBIDDEN_FEATURE_TOKENS:
            if token in lowered:
                raise ValueError(f"feature {name!r} uses a forbidden source ({token}).")


def check_source_columns(columns: Iterable[str]) -> None:
    """Source columns may include keys (txn_id, card_token) but never labels or outputs."""
    for column in columns:
        if column in FORBIDDEN_SOURCE_COLUMNS:
            raise ValueError(f"source column {column!r} must not be read for features.")


@dataclass(frozen=True)
class FeatureTable:
    version: str
    names: tuple[str, ...]
    txn_ids: tuple[str, ...]
    rows: tuple[tuple[float, ...], ...]

    def as_dict(self) -> dict[str, dict[str, float]]:
        return {
            txn_id: dict(zip(self.names, values))
            for txn_id, values in zip(self.txn_ids, self.rows)
        }


class _Window:
    """Events in the last `seconds`, for counting all events or distinct keys."""

    def __init__(self, seconds: int) -> None:
        self.seconds = seconds
        self._events: deque[tuple[float, str]] = deque()
        self._counts: Counter[str] = Counter()

    def advance(self, now: float) -> None:
        cutoff = now - self.seconds
        while self._events and self._events[0][0] <= cutoff:
            _, key = self._events.popleft()
            self._counts[key] -= 1
            if self._counts[key] == 0:
                del self._counts[key]

    def add(self, now: float, key: str) -> None:
        self._events.append((now, key))
        self._counts[key] += 1

    def total(self) -> int:
        return len(self._events)

    def distinct(self) -> int:
        return len(self._counts)


def _epoch(timestamp: str) -> tuple[float, datetime]:
    moment = parse_utc(timestamp)
    return moment.timestamp(), moment


def _median(sorted_values: Sequence[float]) -> float:
    middle = len(sorted_values) // 2
    if len(sorted_values) % 2:
        return sorted_values[middle]
    return (sorted_values[middle - 1] + sorted_values[middle]) / 2


def feature_values(
    *, amount: float, method: str, moment: datetime, has_history: float, vs_median: float,
    card_1h: float, card_prior: float, customer_prior: float,
    device_cards_24h: float, ip_cards_24h: float, ip_txns_24h: float,
) -> tuple[float, ...]:
    """features_v1 values for one transaction, in FEATURE_NAMES order.

    The single definition of the formula. Batch (build_features) and streaming (scoring/stream.py)
    both call it, so the two paths cannot drift apart. Their agreement is tested directly.
    """
    hour = moment.hour
    return (
        math.log1p(amount),
        has_history,
        vs_median,
        1.0 if method == "card" else 0.0,
        1.0 if method == "netbanking" else 0.0,
        1.0 if method == "upi" else 0.0,
        1.0 if method == "wallet" else 0.0,
        hour / 23.0,
        1.0 if 0 <= hour <= 5 else 0.0,
        card_1h,
        card_prior,
        customer_prior,
        device_cards_24h,
        ip_cards_24h,
        ip_txns_24h,
    )


def build_features(records: Iterable[Mapping[str, Any]]) -> FeatureTable:
    """Compute features_v1 for each record. Records need only SOURCE_COLUMNS.

    Records are processed in (timestamp, txn_id) order. Any other keys in a record
    (for example labels) are ignored, so they cannot influence a feature.
    """
    ordered = sorted(records, key=lambda r: (parse_utc(r["timestamp"]), r["txn_id"]))

    card_1h = defaultdict(lambda: _Window(ONE_HOUR))
    device_cards_24h = defaultdict(lambda: _Window(ONE_DAY))
    ip_cards_24h = defaultdict(lambda: _Window(ONE_DAY))
    ip_txns_24h = defaultdict(lambda: _Window(ONE_DAY))
    card_count: Counter[str] = Counter()
    customer_count: Counter[str] = Counter()
    customer_amounts: dict[str, list[float]] = defaultdict(list)

    txn_ids: list[str] = []
    rows: list[tuple[float, ...]] = []

    for record in ordered:
        txn_id = str(record["txn_id"])
        now, moment = _epoch(record["timestamp"])
        amount = float(record["amount"])
        method = str(record["payment_method"])
        customer = str(record["customer_id"])
        card = str(record["card_token"])
        device = str(record["device_id"])
        ip = str(record["ip"])
        if method not in PAYMENT_METHODS:
            raise ValueError(f"{txn_id}: unknown payment method {method!r}; refusing to score.")
        if amount <= 0:
            raise ValueError(f"{txn_id}: amount must be positive.")

        # Advance every window to this moment, then read the EARLIER events only.
        card_1h[card].advance(now)
        device_cards_24h[device].advance(now)
        ip_cards_24h[ip].advance(now)
        ip_txns_24h[ip].advance(now)

        prior_amounts = customer_amounts[customer]
        has_history = 1.0 if prior_amounts else 0.0
        if prior_amounts:
            median = _median(prior_amounts)
            vs_median = math.log(amount / median) if median > 0 else 0.0
        else:
            vs_median = 0.0

        values = feature_values(
            amount=amount,
            method=method,
            moment=moment,
            has_history=has_history,
            vs_median=vs_median,
            card_1h=float(card_1h[card].total()),
            card_prior=float(card_count[card]),
            customer_prior=float(customer_count[customer]),
            device_cards_24h=float(device_cards_24h[device].distinct()),
            ip_cards_24h=float(ip_cards_24h[ip].distinct()),
            ip_txns_24h=float(ip_txns_24h[ip].total()),
        )
        txn_ids.append(txn_id)
        rows.append(values)

        # Now this transaction becomes history for the ones after it.
        card_1h[card].add(now, card)
        device_cards_24h[device].add(now, card)
        ip_cards_24h[ip].add(now, card)
        ip_txns_24h[ip].add(now, card)
        card_count[card] += 1
        customer_count[customer] += 1
        insort(prior_amounts, amount)

    check_feature_names(FEATURE_NAMES)
    return FeatureTable(
        version=FEATURES_VERSION,
        names=FEATURE_NAMES,
        txn_ids=tuple(txn_ids),
        rows=tuple(rows),
    )


def load_records(database_path: Path = DATABASE_PATH) -> list[dict[str, Any]]:
    """Read SOURCE_COLUMNS from silver through a read-only connection."""
    check_source_columns(SOURCE_COLUMNS)
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        cursor = connection.execute(
            f"SELECT {', '.join(SOURCE_COLUMNS)} FROM transactions ORDER BY timestamp, txn_id"
        )
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        connection.close()


def build_feature_table(database_path: Path = DATABASE_PATH) -> FeatureTable:
    return build_features(load_records(database_path))
