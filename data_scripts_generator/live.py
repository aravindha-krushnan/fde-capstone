"""Live event feed: generates simulated transactions and serves them over HTTP.

The feed is in memory and append-only. Each process has an epoch ID, so a
client can tell when the generator restarted and its offsets no longer apply.
Events are unlabelled and outside any fraud ring.
"""

import random
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from .profiles import Profile
from .records import make_transaction

LIVE_PROFILE = Profile(
    transactions=1_000,
    ring_count=0,
    ring_members_per_ring=0,
    disputes=0,
    complaints=0,
    device_events=0,
    evidence_documents=0,
    policies=0,
)


def generate_live_transaction(
    rng: random.Random,
    as_of: datetime,
    sequence: int,
) -> dict[str, Any]:
    row = make_transaction(sequence, LIVE_PROFILE, rng, as_of, live=True)
    row["txn_id"] = f"LIVE-{uuid.uuid4().hex}"
    row["idempotency_key"] = row["txn_id"]
    row["gt_fraud"] = None
    row["gt_ring_id"] = None
    row["fraud_score"] = None
    row["reason_codes"] = []
    return row


class LiveFeed:
    """Thread-safe, append-only list of live events for one generator process."""

    def __init__(self, seed: int) -> None:
        self.epoch = uuid.uuid4().hex
        self._rng = random.Random(seed)
        self._events: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def emit(self) -> dict[str, Any]:
        with self._lock:
            row = generate_live_transaction(
                self._rng, datetime.now(timezone.utc), len(self._events)
            )
            self._events.append(row)
            return row

    def read_after(self, after: int) -> dict[str, Any]:
        """Events at offsets >= after. 'next' is the offset to ask for next time."""
        with self._lock:
            events = self._events[after:]
            return {"epoch": self.epoch, "next": len(self._events), "events": events}


def run_emitter(
    feed: LiveFeed,
    *,
    interval_seconds: float,
    count: int | None,
    stop: threading.Event,
) -> int:
    """Emit events every interval until count is reached or stop is set."""
    emitted = 0
    while (count is None or emitted < count) and not stop.is_set():
        feed.emit()
        emitted += 1
        if count is None or emitted < count:
            stop.wait(interval_seconds)
    return emitted
