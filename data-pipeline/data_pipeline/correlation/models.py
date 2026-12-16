"""Pydantic model that validates one case before it is written (correlation plan, Phase 3).

A case is refused if it has fewer than two members, or no shared entity (FR-06: every case
must say why its members are linked). Entity values must look like tokens, so a raw card
number, an IP address or an e-mail address is refused even if it reaches this far.
Errors hide the rejected values, so no identifier is echoed.
"""

import json
import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

CaseId = Annotated[str, Field(pattern=r"^CASE-[0-9A-F]{16}$")]
TxnId = Annotated[str, Field(pattern=r"^[A-Z]{2,5}-[A-Za-z0-9]{1,32}$")]
# Entity tokens look like CARD-TOKEN-0000251, CUST-0000036, M-20094, IP-SUBNET-TOKEN-00001.
EntityToken = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9-]{2,63}$")]
RunId = Annotated[str, Field(min_length=1, max_length=64)]

_LONG_DIGITS = re.compile(r"\d{12,}")


class CaseIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    case_id: CaseId
    run_id: RunId
    policy_version: Annotated[str, Field(pattern=r"^links_v\d+$")]
    rules_version: Annotated[str, Field(pattern=r"^rules_v\d+$")]
    model_version: Annotated[str, Field(pattern=r"^model_v\d+$")]
    members: list[TxnId] = Field(min_length=2, max_length=500)
    shared_entities: list[EntityToken] = Field(min_length=1, max_length=50)
    created_at: AwareDatetime
    status: Literal["open"] = "open"

    @field_validator("members", "shared_entities")
    @classmethod
    def _unique(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("values must be unique")
        return values

    @field_validator("shared_entities")
    @classmethod
    def _no_long_digit_runs(cls, values: list[str]) -> list[str]:
        # A run of 12+ digits could be a card number. Such a value is never a valid token here.
        if any(_LONG_DIGITS.search(value) for value in values):
            raise ValueError("entity value looks like a raw account number, not a token")
        return values

    def member_rows(self) -> list[dict[str, str]]:
        return [{"case_id": self.case_id, "txn_id": txn} for txn in self.members]

    def storage_row(self) -> dict[str, object]:
        created: datetime = self.created_at
        return {
            "case_id": self.case_id,
            "run_id": self.run_id,
            "policy_version": self.policy_version,
            "rules_version": self.rules_version,
            "model_version": self.model_version,
            "member_count": len(self.members),
            "shared_entities": json.dumps(self.shared_entities),
            "status": self.status,
            "created_at": created.isoformat().replace("+00:00", "Z"),
        }
