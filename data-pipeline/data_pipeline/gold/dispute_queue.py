"""Read-only dispute work queue over the copilot SQLite schema.

Only an allowlisted set of dispute columns is selected. Transaction-level
sensitive fields (card tokens, BIN/last4, IP, device, customer and merchant
identifiers) are never read by this module.

The demo priority flag is a configurable prototype setting. It is not a
card-network or regulatory deadline rule.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..timeutils import parse_utc
from .models import DEFAULT_WINDOW_HOURS, QueueItem, QueueRequest, QueueSourceRow

QUEUE_COLUMNS = (
    "dispute_id",
    "txn_id",
    "reason_code",
    "status",
    "received_at",
    "due_at",
    "evidence_refs",
)


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open an existing database without any write access."""
    resolved = Path(path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Database not found: {resolved}")
    connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def default_as_of(connection: sqlite3.Connection) -> datetime:
    """Use the dataset's as_of metadata so output is reproducible; fall back to now."""
    row = connection.execute(
        "SELECT value FROM metadata WHERE key = 'as_of'"
    ).fetchone()
    if row is None:
        return datetime.now(timezone.utc)
    return parse_utc(row["value"])


PRIORITY_RULE = (
    "Configured, not validated: 0 = overdue; 1 = due inside the window with no evidence on file; "
    "2 = due inside the window with evidence on file; 3 = due after the window. "
    "Within a tier, earlier due date first, then dispute_id. Amount is not part of the rule."
)
PRIORITY_REASONS = {
    0: "overdue",
    1: "due inside the window, no evidence on file",
    2: "due inside the window, evidence on file",
    3: "due after the window",
}


def priority_tier(overdue: bool, demo_priority: bool, evidence_count: int) -> int:
    """Tier for one open dispute under PRIORITY_RULE."""
    if overdue:
        return 0
    if demo_priority:
        return 1 if evidence_count == 0 else 2
    return 3


def at_risk_count(queue: list[dict[str, Any]]) -> int:
    """Disputes overdue or due inside the window. The copilot's deadline answer uses the same flag."""
    return sum(1 for item in queue if item["demo_priority"])


def build_queue(
    connection: sqlite3.Connection,
    *,
    as_of: datetime | None = None,
    window_hours: float = DEFAULT_WINDOW_HOURS,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return open disputes in priority order (PRIORITY_RULE), with demo priority flags.

    Arguments are validated by QueueRequest; each row read from SQLite is
    validated by QueueSourceRow; each output row is validated by QueueItem.
    Any failure raises pydantic.ValidationError (a ValueError) and no partial
    queue is returned.
    """
    request = QueueRequest(as_of=as_of, window_hours=window_hours, limit=limit)
    now = (
        request.as_of.astimezone(timezone.utc)
        if request.as_of is not None
        else default_as_of(connection)
    )

    # No SQL LIMIT: the limit applies after ranking, so it cannot drop a higher-priority tier.
    sql = (
        f"SELECT {', '.join(QUEUE_COLUMNS)} FROM disputes "
        "WHERE status = ? ORDER BY due_at ASC, dispute_id ASC"
    )
    parameters: list[Any] = ["open"]

    ranked: list[tuple[int, datetime, str, dict[str, Any]]] = []
    for row in connection.execute(sql, parameters):
        source = QueueSourceRow.model_validate(dict(row))
        hours_until_due = (source.due_at - now) / timedelta(hours=1)
        overdue = hours_until_due < 0
        demo_priority = hours_until_due <= request.window_hours
        evidence_count = len(source.evidence_refs)
        tier = priority_tier(overdue, demo_priority, evidence_count)
        item = QueueItem(
            dispute_id=source.dispute_id,
            txn_id=source.txn_id,
            reason_code=source.reason_code,
            status=source.status,
            received_at=row["received_at"],
            due_at=row["due_at"],
            hours_until_due=round(hours_until_due, 1),
            evidence_count=evidence_count,
            overdue=overdue,
            demo_priority=demo_priority,
            priority_tier=tier,
            priority_reason=PRIORITY_REASONS[tier],
        )
        ranked.append((tier, source.due_at, source.dispute_id, item.model_dump()))
    ranked.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    queue = [entry[3] for entry in ranked]
    return queue[: request.limit] if request.limit is not None else queue


def format_table(rows: list[dict[str, Any]]) -> str:
    """Plain-text table for the terminal. Keys match build_queue output."""
    headers = (
        ("priority", 8),
        ("dispute_id", 12),
        ("txn_id", 12),
        ("reason_code", 24),
        ("due_at", 20),
        ("hours", 8),
        ("evidence", 8),
    )
    lines = ["  ".join(name.ljust(width) for name, width in headers)]
    for row in rows:
        if row["overdue"]:
            priority = "OVERDUE"
        elif row["demo_priority"]:
            priority = "DUE<=WIN"
        else:
            priority = ""
        cells = (
            priority,
            row["dispute_id"],
            row["txn_id"],
            row["reason_code"],
            row["due_at"],
            f"{row['hours_until_due']:.1f}",
            str(row["evidence_count"]),
        )
        lines.append(
            "  ".join(
                cell.ljust(width) for cell, (_, width) in zip(cells, headers)
            ).rstrip()
        )
    return "\n".join(lines)
