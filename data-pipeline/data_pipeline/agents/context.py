"""Shared case context for the review agents, and the findings they write into it.

- A Finding is what one agent concludes about one case. Its summary is built from fixed templates
  (counts, IDs, labels). Its refs must match the pseudonymous ID formats below, so a raw IP, card
  number or name cannot be stored in a finding even if an agent has one in hand.
- CaseContext holds the findings of one run and a small set of shared facts (transaction IDs,
  merchant IDs, the ring verdict). Later agents read the facts that earlier agents wrote. Nothing
  here is persisted except through the trace table in agent_trace.py.
"""

import re
from dataclasses import dataclass, field
from typing import Any

REF_PATTERN = re.compile(
    r"^(TXN-[A-Za-z0-9]{1,32}|DISP-[0-9]{1,12}|M-[0-9]{1,12}|CASE-[0-9A-F]{16}|DEVICE-TOKEN-[0-9]{1,12})$"
)
LONG_DIGITS = re.compile(r"\d{9,}")
MAX_SUMMARY = 400
MAX_REFS = 60


class FindingError(ValueError):
    """A finding was refused because a reference or summary does not match the allowed formats."""


@dataclass(frozen=True)
class Finding:
    agent: str
    kind: str
    summary: str
    refs: tuple[str, ...]
    values: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.summary) > MAX_SUMMARY or LONG_DIGITS.search(self.summary):
            raise FindingError("summary refused: too long or contains a long number")
        if len(self.refs) > MAX_REFS:
            raise FindingError("too many references")
        for ref in self.refs:
            if not REF_PATTERN.match(ref):
                raise FindingError("reference refused: not an allowed pseudonymous ID")
        for key, value in self.values.items():
            if isinstance(value, str) and LONG_DIGITS.search(value):
                raise FindingError(f"value refused for {key}")

    def as_dict(self) -> dict[str, Any]:
        return {"agent": self.agent, "kind": self.kind, "summary": self.summary,
                "refs": list(self.refs), "values": dict(self.values)}


@dataclass
class CaseContext:
    case_id: str
    findings: list[Finding] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def add(self, finding: Finding) -> None:
        self.findings.append(finding)

    def finding(self, kind: str) -> Finding | None:
        return next((f for f in self.findings if f.kind == kind), None)
