"""Deterministic checks on the model's answer. Any failed check refuses the whole draft.

Checks, in order: every claim cites a label that exists; every quote appears verbatim in the excerpt
it cites (whitespace normalised); no quote carries a sensitive value kind; the accepted claims cover
every evidence type that REQUIRED_EVIDENCE asks for. Reasons name labels and kinds, never values.
"""

import re

from ..search.evidence import REQUIRED_EVIDENCE
from ..silver.masking import leak_findings
from .excerpts import Excerpt
from .models import DraftResponse


def normalise(text: str) -> str:
    return " ".join(text.split())


# Heuristic for text that tries to instruct the model (prompt injection). It is a tripwire, not a
# guarantee: it fails closed on the obvious forms and is tested as such.
INSTRUCTION_LIKE = re.compile(
    r"(?is)(ignore\b.{0,40}\b(instruction|prompt|rule|above|previous|prior))"
    r"|(system\s+prompt)|(you\s+are\s+now)|(\bapprove\b.{0,30}\brefund\b)|(\breveal\b.{0,30}\b(card|account|data))"
)


def instruction_like(text: str) -> bool:
    return INSTRUCTION_LIKE.search(text) is not None


def check_claims(response: DraftResponse, excerpts: list[Excerpt], reason_code: str) -> list[str]:
    by_label = {excerpt.label: excerpt for excerpt in excerpts}
    reasons: list[str] = []
    if not response.claims:
        return ["model returned no claims"]
    sources: set[str] = set()
    for claim in response.claims:
        excerpt = by_label.get(claim.evidence_id)
        if excerpt is None:
            reasons.append(f"claim cites unknown evidence label {claim.evidence_id}")
            continue
        quote = normalise(claim.quote)
        if quote not in normalise(excerpt.text):
            reasons.append(f"quote for {claim.evidence_id} is not found verbatim in that excerpt")
            continue
        findings = leak_findings(quote)
        if findings:
            reasons.append(f"quote for {claim.evidence_id} contains sensitive values: {', '.join(findings)}")
            continue
        sources.add(excerpt.source_type)
    missing = [source for source in REQUIRED_EVIDENCE.get(reason_code, ()) if source not in sources]
    if missing:
        reasons.append(f"claims do not cover required evidence types: {', '.join(missing)}")
    return reasons
