"""Live drafting pass on the names revision, with a leak scan of every prompt and response (W1, Phase 4).

Runs draft_dispute for every dispute in the database as an analyst, using the configured model
(LLM_MODEL in .env). The model call is wrapped so the prompt and the response are kept in memory
only. They are scanned for names and other sensitive kinds, and only counts are printed. Nothing
is written to disk except the dispute_drafts rows that draft_dispute always writes to the database.

Run from data-pipeline/ with COPILOT_TOKEN_KEY set and the database built from the names revision:
    python scripts/live_drafting_name_check.py --db ../database/copilot-names-v4.sqlite3
"""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "data-pipeline"))

from data_pipeline.drafting import llm
from data_pipeline.drafting.service import draft_dispute
from data_pipeline.search.authz import Principal
from data_pipeline.silver.masking import leak_findings, leak_names
from data_pipeline.silver.names import KNOWN_FULL_NAME_PATTERN

CANARY = "Qorvelle"


def _scan(text: str) -> dict:
    return {
        "pool_full_name": bool(KNOWN_FULL_NAME_PATTERN.search(text)),
        "canary": CANARY in text,
        "greeting_or_signoff_name": leak_names(text),
        "leak_gate_kinds": sorted(leak_findings(text)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()

    model = llm.configured_model()
    if not model:
        print("LLM is not configured (LLM_MODEL is empty). Nothing was run.")
        return 2
    if not os.environ.get("COPILOT_TOKEN_KEY"):
        print("COPILOT_TOKEN_KEY is not set. Masking would refuse names. Nothing was run.")
        return 2

    recorded: list[dict] = []

    def recording_call(instructions: str, input_text: str, *, model: str) -> str:
        try:
            output = llm.call_model(instructions, input_text, model=model)
        except llm.LLMUnavailable as error:
            recorded.append({"prompt": instructions + input_text, "output": "", "error": type(error).__name__})
            raise
        recorded.append({"prompt": instructions + input_text, "output": output, "error": None})
        return output

    principal = Principal(role="analyst", merchant_id=None, entitlements=frozenset())
    connection = sqlite3.connect(args.db)
    dispute_ids = [r[0] for r in connection.execute("SELECT dispute_id FROM disputes ORDER BY dispute_id")]
    connection.close()

    statuses: dict[str, int] = {}
    for dispute_id in dispute_ids:
        result = draft_dispute(args.db, dispute_id, principal, use_llm=True, model=model, model_call=recording_call)
        statuses[result.get("status", "unknown")] = statuses.get(result.get("status", "unknown"), 0) + 1

    prompt_scans = [_scan(item["prompt"]) for item in recorded]
    output_scans = [_scan(item["output"]) for item in recorded if item["output"]]

    connection = sqlite3.connect(args.db)
    stored = connection.execute("SELECT letter, claims, notes, missing FROM dispute_drafts").fetchall()
    connection.close()
    stored_text = [" ".join(str(v or "") for v in row) for row in stored]
    stored_scans = [_scan(text) for text in stored_text]

    def count(scans: list[dict], key: str) -> int:
        return sum(1 for s in scans if (s[key] if key != "leak_gate" else s["leak_gate_kinds"]))

    summary = {
        "model": model,
        "disputes_run": len(dispute_ids),
        "draft_statuses": statuses,
        "model_calls": len(recorded),
        "model_call_errors": sum(1 for r in recorded if r["error"]),
        "prompts_scanned": len(prompt_scans),
        "prompts_with_pool_name": count(prompt_scans, "pool_full_name"),
        "prompts_with_canary": count(prompt_scans, "canary"),
        "prompts_with_greeting_or_signoff_name": count(prompt_scans, "greeting_or_signoff_name"),
        "prompts_failing_leak_gate": count(prompt_scans, "leak_gate"),
        "responses_scanned": len(output_scans),
        "responses_with_pool_name": count(output_scans, "pool_full_name"),
        "responses_with_canary": count(output_scans, "canary"),
        "responses_with_greeting_or_signoff_name": count(output_scans, "greeting_or_signoff_name"),
        "stored_drafts_scanned": len(stored_scans),
        "stored_drafts_with_pool_name": count(stored_scans, "pool_full_name"),
        "stored_drafts_with_canary": count(stored_scans, "canary"),
        "stored_drafts_with_greeting_or_signoff_name": count(stored_scans, "greeting_or_signoff_name"),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
