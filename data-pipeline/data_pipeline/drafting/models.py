"""Shape of the model's answer. Anything outside these keys is refused (extra keys are not allowed)."""

from pydantic import BaseModel, ConfigDict, Field


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    evidence_id: str = Field(pattern=r"^E[0-9]{1,2}$")
    quote: str = Field(min_length=8, max_length=300)


class DraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    evidence_addresses_reason: bool
    gap_note: str = Field(default="", max_length=300)
    claims: list[Claim] = Field(default_factory=list, max_length=6)
