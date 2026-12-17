"""Pydantic models for the dispute queue: request, database rows, and output.

- QueueRequest validates caller arguments (as_of, window, limit).
- QueueSourceRow validates each row read from SQLite before it is used.
- QueueItem validates each output row, so the output shape is fixed and
  extra fields (for example card or network data) are rejected.

Errors hide the rejected input values.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

DEFAULT_WINDOW_HOURS = 48.0

NonEmpty = Annotated[str, Field(min_length=1)]


class QueueRequest(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    as_of: AwareDatetime | None = None
    window_hours: float = Field(default=DEFAULT_WINDOW_HOURS, ge=0)
    limit: int | None = Field(default=None, gt=0)


class QueueSourceRow(BaseModel):
    """One open dispute as read from the disputes table (allowlisted columns)."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    dispute_id: NonEmpty
    txn_id: NonEmpty
    reason_code: NonEmpty
    status: Literal["open"]
    received_at: AwareDatetime
    due_at: AwareDatetime
    evidence_refs: list[NonEmpty] = Field(default_factory=list)

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def _parse_evidence_refs(cls, value: Any) -> Any:
        if isinstance(value, str):
            return json.loads(value or "[]")
        return value


class QueueItem(BaseModel):
    """One row of queue output. Fixed shape; extra keys are rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    dispute_id: NonEmpty
    txn_id: NonEmpty
    reason_code: NonEmpty
    status: Literal["open"]
    received_at: str
    due_at: str
    hours_until_due: float
    evidence_count: int = Field(ge=0)
    overdue: bool
    demo_priority: bool
    # Configured priority tier (see gold/dispute_queue.py PRIORITY_RULE). 0 is the most urgent.
    priority_tier: int = Field(ge=0, le=3)
    priority_reason: NonEmpty

    @model_validator(mode="after")
    def _overdue_is_inside_window(self) -> "QueueItem":
        # An overdue item is always inside the demo window.
        if self.overdue and not self.demo_priority:
            raise ValueError("An overdue item must also carry the demo priority flag.")
        return self
