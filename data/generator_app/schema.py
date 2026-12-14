from datetime import datetime, timezone


DISPUTE_FIELDS = [
    "dispute_id",
    "txn_id",
    "reason_code",
    "received_at",
    "due_at",
    "evidence_refs",
    "status",
    "outcome",
    "source_system",
]


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )
