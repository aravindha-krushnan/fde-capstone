"""Pydantic models that validate transaction and dispute rows before storage.

Every row passes through one of these models before any SQLite write. A row
that fails validation raises pydantic.ValidationError (a ValueError subclass)
and nothing is written. Errors hide the rejected input values, so a rejected
card token or other sensitive value is not echoed into logs or exceptions.
"""

import json
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from .masking import PAN_PATTERN

NonEmpty = Annotated[str, Field(min_length=1)]
PaymentMethod = Literal["card", "upi", "wallet", "netbanking"]
DisputeStatus = Literal["open", "responded"]
DisputeOutcome = Literal["won", "lost"]


def _parse_json_list(value: Any) -> Any:
    """Accept a JSON list string (as found in CSV/JSONL) or an empty string."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return json.loads(value)
    return value


class TransactionIn(BaseModel):
    """One payment transaction, as read from CSV, JSONL, or the live stream."""

    model_config = ConfigDict(hide_input_in_errors=True)

    txn_id: NonEmpty
    timestamp: AwareDatetime
    amount: Decimal = Field(gt=0)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    payment_method: PaymentMethod
    card_token: NonEmpty
    bin: NonEmpty
    last4: Annotated[str, Field(pattern=r"^\d{4}$")]
    customer_id: NonEmpty
    merchant_id: NonEmpty
    device_id: NonEmpty
    ip: NonEmpty
    fraud_score: float | None = None
    reason_codes: list[str] = Field(default_factory=list)
    gt_fraud: Literal[0, 1] | None = None
    gt_ring_id: str | None = None
    source_transaction_type: NonEmpty
    source_system: NonEmpty = "synthetic_payment_simulator"
    idempotency_key: str | None = None

    @field_validator("fraud_score", "gt_fraud", "gt_ring_id", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        return None if value == "" else value

    @field_validator("reason_codes", mode="before")
    @classmethod
    def _parse_reason_codes(cls, value: Any) -> Any:
        return _parse_json_list(value)

    @field_validator("card_token")
    @classmethod
    def _reject_pan_shaped_token(cls, value: str) -> str:
        # The message is fixed; it must not repeat the value.
        if PAN_PATTERN.search(value):
            raise ValueError("Card token must not contain a PAN-shaped value.")
        return value

    @model_validator(mode="after")
    def _default_idempotency_key(self) -> "TransactionIn":
        if self.idempotency_key is None:
            self.idempotency_key = self.txn_id
        return self


class DisputeIn(BaseModel):
    """One dispute, as read from CSV or XML."""

    model_config = ConfigDict(hide_input_in_errors=True)

    dispute_id: NonEmpty
    txn_id: NonEmpty
    reason_code: NonEmpty
    received_at: AwareDatetime
    due_at: AwareDatetime
    evidence_refs: list[NonEmpty] = Field(default_factory=list)
    status: DisputeStatus
    outcome: DisputeOutcome | None = None
    source_system: NonEmpty = "synthetic_dispute_simulator"

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def _parse_evidence_refs(cls, value: Any) -> Any:
        return _parse_json_list(value)

    @field_validator("outcome", mode="before")
    @classmethod
    def _blank_outcome_to_none(cls, value: Any) -> Any:
        return None if value == "" else value

    @model_validator(mode="after")
    def _due_not_before_received(self) -> "DisputeIn":
        if self.due_at < self.received_at:
            raise ValueError("due_at must not be before received_at.")
        return self
