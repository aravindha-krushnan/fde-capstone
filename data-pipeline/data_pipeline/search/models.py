"""Validation of one indexed chunk before it is written (retrieval plan, Phase 2).

A chunk is refused if its text still contains any sensitive value kind (the leak gate in
silver/masking.py), if its identifiers do not match the expected shapes, or if its visibility is
unknown. Errors name the kinds of finding, never the values, and the input is hidden in errors.
"""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..silver.masking import leak_findings

SourceType = Literal["merchant_evidence", "risk_policy", "complaint"]
Visibility = Literal["general", "restricted"]
ReasonCode = Literal["goods_not_received", "service_not_provided", "fraudulent_transaction", "duplicate_processing"]
PaymentMethod = Literal["card", "upi", "wallet", "netbanking"]

DocId = Annotated[str, Field(pattern=r"^[A-Z]+-[A-Z0-9-]+#\d{3}$")]
SourceId = Annotated[str, Field(pattern=r"^[A-Z]+-[A-Z0-9-]+$")]
TxnId = Annotated[str, Field(pattern=r"^TXN-[A-Za-z0-9]{1,32}$")]
MerchantId = Annotated[str, Field(pattern=r"^M-[0-9]{1,12}$")]
DisputeId = Annotated[str, Field(pattern=r"^DISP-[0-9]{1,12}$")]
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SearchDocIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)

    doc_id: DocId
    source_type: SourceType
    source_id: SourceId
    chunk_no: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=4000)
    txn_id: TxnId | None = None
    dispute_id: DisputeId | None = None
    merchant_id: MerchantId | None = None
    reason_code: ReasonCode | None = None
    payment_method: PaymentMethod | None = None
    event_date: str | None = None
    visibility: Visibility = "general"
    index_version: Annotated[str, Field(pattern=r"^idx_[0-9a-f]{12}$")]

    @field_validator("text")
    @classmethod
    def _no_sensitive_values(cls, text: str) -> str:
        findings = leak_findings(text)
        if findings:
            raise ValueError("chunk text still contains sensitive value kinds: " + ", ".join(findings))
        return text

    @field_validator("event_date")
    @classmethod
    def _iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not _DATE.match(value):
            raise ValueError("event_date must be YYYY-MM-DD")
        date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def _offsets_and_id(self) -> "SearchDocIn":
        if self.char_end < self.char_start:
            raise ValueError("char_end must not be before char_start")
        if self.doc_id != f"{self.source_id}#{self.chunk_no:03d}":
            raise ValueError("doc_id must be source_id#chunk_no")
        return self
