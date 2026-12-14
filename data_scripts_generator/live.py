"""Live mode: append simulated transactions to live_data/transactions.jsonl.

This project only writes files. The copilot's data pipeline reads that file
and loads new events into the database (data_pipeline.build.sync_live_events).
"""

import json
import random
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .profiles import Profile
from .records import make_transaction

# Live events are unlabelled and outside any fraud ring.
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

DEFAULT_LIVE_DIR = Path(__file__).resolve().parents[1] / "live_data"
LIVE_FILE_NAME = "transactions.jsonl"


@dataclass(frozen=True)
class StreamResult:
    written: int
    stopped_by_user: bool
    output_path: Path


def generate_live_transaction(
    rng: random.Random,
    as_of: datetime,
    sequence: int,
) -> dict[str, Any]:
    row = make_transaction(sequence, LIVE_PROFILE, rng, as_of, live=True)
    row["gt_fraud"] = None
    row["gt_ring_id"] = None
    row["fraud_score"] = None
    row["reason_codes"] = []
    return row


def stream_live_transactions(
    live_dir: Path,
    *,
    count: int | None,
    interval_seconds: float,
    seed: int,
) -> StreamResult:
    """Append events to live_dir/transactions.jsonl.

    Runs until count events are written, or forever when count is None.
    Ctrl+C stops the stream cleanly.
    """
    live_dir.mkdir(parents=True, exist_ok=True)
    output_path = live_dir / LIVE_FILE_NAME
    rng = random.Random(seed)
    written = 0
    stopped_by_user = False
    try:
        with output_path.open("a", encoding="utf-8", newline="\n") as output:
            while count is None or written < count:
                row = generate_live_transaction(
                    rng, datetime.now(timezone.utc), written
                )
                row["txn_id"] = f"LIVE-{uuid.uuid4().hex}"
                row["idempotency_key"] = row["txn_id"]
                output.write(json.dumps(row, separators=(",", ":")) + "\n")
                output.flush()
                written += 1
                if count is None or written < count:
                    time.sleep(interval_seconds)
    except KeyboardInterrupt:
        stopped_by_user = True
    return StreamResult(written, stopped_by_user, output_path)
