"""UTC timestamp helpers for the pipeline (the generator keeps its own copy)."""

from datetime import datetime, timezone


def iso_utc(value: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC with a trailing Z, to the second."""
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp that carries a UTC offset; return it in UTC.

    Raises ValueError for malformed text or a timestamp without an offset.
    """
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp must include a UTC offset: {value}")
    return parsed.astimezone(timezone.utc)
