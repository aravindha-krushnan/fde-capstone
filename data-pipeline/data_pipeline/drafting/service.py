"""Draft one dispute's representment. Order of checks (drafting plan, Build order):

1. Authorised evidence (dispute_evidence applies the scope rules; AccessDenied propagates).
2. Required evidence types present. Otherwise: 'insufficient', and no model call.
3. Excerpt text loaded for those authorised items only.
4. Model switched off or not configured: 'llm_disabled' or 'llm_unavailable'. No letter.
5. Prompt passes the leak gate before it is sent. Otherwise: 'refused', and nothing is sent.
6. Model answer passes the leak gate, matches the schema, and says whether the evidence addresses
   the reason. Otherwise: 'refused' or 'insufficient_relevance'.
7. Every claim is checked against the excerpt it cites. Any failure: 'refused'.
8. Letter is composed from the accepted quotes and passes the leak gate. Then: 'drafted'.

Every attempt is stored in dispute_drafts. A letter is only ever produced at step 8.
"""

import hashlib
import json
import logging
import sqlite3
from functools import partial
from pathlib import Path
from typing import Callable

from pydantic import ValidationError

from ..search.authz import Principal
from ..search.evidence import dispute_evidence
from ..silver.masking import leak_findings
from .excerpts import Excerpt, load_excerpts
from .letter import compose_letter
from .llm import INSTRUCTIONS, LLMUnavailable, call_model, configured_model
from .models import DraftResponse
from .store import write_draft
from .validate import check_claims, instruction_like

audit_log = logging.getLogger("data_pipeline.drafting.audit")

ModelCall = Callable[..., str]


def _dispute_row(database_path: Path, dispute_id: str) -> sqlite3.Row | None:
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            """
            SELECT disp.dispute_id, disp.txn_id, disp.reason_code, disp.due_at, t.amount, t.currency
            FROM disputes disp JOIN transactions t ON t.txn_id = disp.txn_id
            WHERE disp.dispute_id = ?
            """,
            (dispute_id,),
        ).fetchone()
    finally:
        connection.close()


def _build_input(reason_code: str, excerpts: list[Excerpt]) -> str:
    blocks = [f'<excerpt label="{e.label}" source="{e.source_type}">\n{e.text}\n</excerpt>' for e in excerpts]
    return (
        "Return the JSON object described in the instructions.\n"
        f"Reason code: {reason_code}\n\nEvidence excerpts:\n" + "\n\n".join(blocks)
    )


def _record(database_path: Path, base: dict, **fields) -> dict:
    record = {**base, **fields}
    record["draft_id"] = write_draft(database_path, record)
    if record["status"] == "refused":
        audit_log.warning("draft refused: dispute=%s reason=%s", base["dispute_id"], record.get("notes"))
    return record


def draft_dispute(
    database_path: Path,
    dispute_id: str,
    principal: Principal,
    *,
    use_llm: bool = True,
    model: str | None = None,
    model_call: ModelCall | None = None,
) -> dict:
    evidence = dispute_evidence(database_path, dispute_id, principal)
    if evidence["status"] == "unknown_dispute":
        return {"dispute_id": dispute_id, "status": "unknown_dispute"}
    row = _dispute_row(database_path, dispute_id)
    if row is None:
        return {"dispute_id": dispute_id, "status": "unknown_dispute"}

    base = {"dispute_id": dispute_id, "txn_id": row["txn_id"], "letter": None, "claims": []}
    if evidence["status"] != "complete":
        return _record(
            database_path, base, status="insufficient", missing=evidence["missing"],
            notes=f"required evidence missing: {', '.join(evidence['missing']) or 'no requirements defined'}",
        )

    excerpts = load_excerpts(database_path, evidence["items"])
    if len(excerpts) != len(evidence["items"]):
        return _record(database_path, base, status="insufficient", missing=[], notes="evidence text not found")

    suspicious = [e.label for e in excerpts if instruction_like(e.text)]
    if suspicious:
        audit_log.warning("draft refused: instruction-like text in authorised evidence (%s)", ", ".join(suspicious))
        return _record(database_path, base, status="refused",
                       notes=f"evidence {', '.join(suspicious)} contains instruction-like text; nothing was sent")

    if not use_llm:
        return _record(database_path, base, status="llm_disabled", notes="model not used for this run")
    model_name = model or configured_model()
    if not model_name:
        return _record(database_path, base, status="llm_unavailable", notes="LLM_MODEL is not set")

    input_text = _build_input(row["reason_code"], excerpts)
    prompt_hash = hashlib.sha256((INSTRUCTIONS + input_text).encode("utf-8")).hexdigest()
    base.update(model=model_name, prompt_sha256=prompt_hash)

    findings = leak_findings(INSTRUCTIONS + input_text)
    if findings:
        return _record(database_path, base, status="refused",
                       notes=f"prompt contains sensitive values: {', '.join(findings)}; nothing was sent")

    call = model_call or partial(call_model, database_path=database_path)  # records token usage
    try:
        raw = call(INSTRUCTIONS, input_text, model=model_name)
    except LLMUnavailable as error:
        return _record(database_path, base, status="llm_unavailable", notes=f"model call failed: {error}")

    findings = leak_findings(raw)
    if findings:
        return _record(database_path, base, status="refused",
                       notes=f"model response contains sensitive values: {', '.join(findings)}")
    try:
        answer = DraftResponse.model_validate_json(raw)
    except ValidationError:
        return _record(database_path, base, status="refused",
                       notes="model response did not match the required schema")

    if not answer.evidence_addresses_reason:
        return _record(database_path, base, status="insufficient_relevance",
                       notes=answer.gap_note or "evidence does not address the reason code")

    reasons = check_claims(answer, excerpts, row["reason_code"])
    if reasons:
        return _record(database_path, base, status="refused", notes="; ".join(reasons))

    by_label = {e.label: e for e in excerpts}
    quotes = [(by_label[c.evidence_id].citation, c.quote.strip()) for c in answer.claims]
    letter = compose_letter(
        dispute_id=dispute_id, reason_code=row["reason_code"], txn_id=row["txn_id"],
        amount=row["amount"], currency=row["currency"], due_at=row["due_at"], quotes=quotes,
    )
    if leak_findings(letter):
        return _record(database_path, base, status="refused", notes="letter contains sensitive values")

    claims = [
        {"label": c.evidence_id, "citation": by_label[c.evidence_id].citation,
         "source_type": by_label[c.evidence_id].source_type, "quote": c.quote}
        for c in answer.claims
    ]
    return _record(database_path, {**base, "claims": claims}, status="drafted",
                   letter=letter, notes=answer.gap_note)
