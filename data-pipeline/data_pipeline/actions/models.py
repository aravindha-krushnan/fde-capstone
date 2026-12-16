"""Validation of a privileged-action proposal and of the actor who makes it (approval plan, Storage).

A proposal is refused if its free text still contains a sensitive value kind (the leak gate in
silver/masking.py), if identifiers do not match the expected shapes, or if the amount does not fit
the action type. Errors name kinds of finding, never the values.
"""

import hashlib
import json
import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..silver.masking import leak_findings
from .policy import ACTION_TYPES

ActionType = Literal["payout_hold", "refund", "representment"]
DisputeTarget = Annotated[str, Field(pattern=r"^DISP-[0-9]{1,12}$")]
DraftId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
MerchantTarget = Annotated[str, Field(pattern=r"^M-[0-9]{1,12}$")]
TxnTarget = Annotated[str, Field(pattern=r"^TXN-[A-Za-z0-9]{1,32}$")]
EvidenceRef = Annotated[str, Field(pattern=r"^[A-Z]+-[A-Z0-9-]+(#\d{3})?$", max_length=64)]
CaseRef = Annotated[str, Field(pattern=r"^CASE-[A-Za-z0-9-]{1,60}$")]
IdempotencyKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")]
ActorId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9._-]{1,63}$")]
ActorRole = Annotated[str, Field(pattern=r"^[a-z_]{3,32}$")]
_ACTION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class ActorIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    id: ActorId
    role: ActorRole


class ProposalIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    action_type: ActionType
    target: str
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    reason: str = Field(min_length=10, max_length=500)
    expected_impact: str = Field(min_length=5, max_length=300)
    rollback_plan: str = Field(min_length=5, max_length=300)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=10)
    case_id: CaseRef | None = None
    draft_id: DraftId | None = None
    idempotency_key: IdempotencyKey

    @model_validator(mode="after")
    def _check_shape(self):
        if self.action_type not in ACTION_TYPES:
            raise ValueError("unknown action type")
        if self.action_type == "payout_hold":
            if not re.fullmatch(r"M-[0-9]{1,12}", self.target):
                raise ValueError("payout_hold needs a merchant target")
            if self.draft_id is not None:
                raise ValueError("draft_id applies only to representment")
        elif self.action_type == "representment":
            if not re.fullmatch(r"DISP-[0-9]{1,12}", self.target):
                raise ValueError("representment needs a dispute target")
            if self.draft_id is None:
                raise ValueError("representment needs a draft_id from the drafting step")
            if self.amount is not None or self.currency is not None:
                raise ValueError("representment takes its amount and currency from the transaction")
        else:
            if not re.fullmatch(r"TXN-[A-Za-z0-9]{1,32}", self.target):
                raise ValueError("refund needs a transaction target")
            if self.draft_id is not None:
                raise ValueError("draft_id applies only to representment")
            if self.amount is None or self.amount <= 0:
                raise ValueError("refund needs a positive amount")
            if self.currency is None:
                raise ValueError("refund needs a currency")
        for name, text in (
            ("reason", self.reason),
            ("expected_impact", self.expected_impact),
            ("rollback_plan", self.rollback_plan),
        ):
            findings = leak_findings(text)
            if findings:
                raise ValueError(f"{name} contains sensitive values: {', '.join(findings)}")
        return self

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def proposal_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def is_action_id(value: str) -> bool:
    return bool(_ACTION_ID.match(value))


def check_free_text(text: str, field_name: str) -> None:
    """Refuse free text that still holds a sensitive value kind. Used for decision reasons."""
    findings = leak_findings(text)
    if findings:
        raise ValueError(f"{field_name} contains sensitive values: {', '.join(findings)}")
