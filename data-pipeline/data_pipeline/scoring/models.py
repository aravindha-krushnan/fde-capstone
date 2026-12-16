"""Pydantic model that validates one score row before it is written (scoring plan, Phase 5).

A row that fails validation raises pydantic.ValidationError and nothing is written.
Errors hide the rejected values, so no transaction or card identifier is echoed.

Every score must carry at least one reason code (FR-06). Code names are upper-case
words so they read the same in the database, the API and the analyst console.
"""

import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

ReasonCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]


class ScoreIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    txn_id: Identifier
    run_id: Identifier
    rules_version: Annotated[str, Field(pattern=r"^rules_v\d+$")]
    model_version: Annotated[str, Field(pattern=r"^model_v\d+$")]
    score: float = Field(ge=0.0, le=1.0)
    alert: Literal[0, 1]
    reason_codes: list[ReasonCode] = Field(min_length=1, max_length=20)
    scored_at: AwareDatetime

    @field_validator("reason_codes")
    @classmethod
    def _no_duplicate_codes(cls, codes: list[str]) -> list[str]:
        if len(set(codes)) != len(codes):
            raise ValueError("reason codes must be unique")
        return codes

    def storage_row(self) -> dict[str, object]:
        """Values in the order the scores table expects; reason codes as a JSON list."""
        scored_at: datetime = self.scored_at
        return {
            "txn_id": self.txn_id,
            "run_id": self.run_id,
            "rules_version": self.rules_version,
            "model_version": self.model_version,
            "score": float(self.score),
            "alert": int(self.alert),
            "reason_codes": json.dumps(self.reason_codes),
            "scored_at": scored_at.isoformat().replace("+00:00", "Z"),
        }
