"""DeepEval evaluation of the representment drafts (Requirement 2: evaluation framework).

Input: the drafts stored in `dispute_drafts` (status drafted) of the database given. Each draft's
excerpts are rebuilt with the same functions the drafting service uses, for an analyst principal, so
the judge sees the text the model saw.

Two layers:
- Deterministic (no model call, always run): every quote is a substring of its labelled excerpt; no
  clear sensitive value appears in the letter, the stored claims or the rebuilt prompt; refused
  drafts have no letter.
- DeepEval, LLM-as-judge (only with judge=True, and only with the configured model and key):
  FaithfulnessMetric (is the letter supported by the excerpts it cites) and GEval (is the letter a
  usable draft). These judgements are model outputs. They are reported with their reasons.

Gates are configured prototype thresholds, not validated values.
"""

import os

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")  # Set before deepeval is imported.

import json  # noqa: E402
import sqlite3  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from data_pipeline.build import DATABASE_PATH  # noqa: E402
from data_pipeline.drafting.excerpts import Excerpt, load_excerpts  # noqa: E402
from data_pipeline.drafting.llm import INSTRUCTIONS, configured_model  # noqa: E402
from data_pipeline.drafting.service import _build_input  # noqa: E402
from data_pipeline.drafting.validate import normalise  # noqa: E402
from data_pipeline.search.authz import Principal  # noqa: E402
from data_pipeline.search.evidence import dispute_evidence  # noqa: E402
from data_pipeline.silver.masking import leak_findings  # noqa: E402

FAITHFULNESS_GATE = 0.8   # Configured: mean FaithfulnessMetric score over drafted letters.
QUALITY_GATE = 0.7        # Configured: mean GEval letter-quality score.
ANALYST = Principal(role="analyst", merchant_id=None, entitlements=frozenset())

QUALITY_CRITERIA = (
    "Judge whether the representment letter is a usable draft for the analyst. The letter is composed "
    "from two sources, and both are allowed: (a) the dispute and transaction record: the dispute ID, "
    "reason code, transaction ID, amount, currency and response due date, which are given in the input; "
    "(b) the evidence quotes, each cited by a source citation ID that appears in the evidence block. "
    "The letter must name the reason code and the transaction, present each quote with its citation ID, "
    "and ask the network for a review in neutral, professional language. Penalise any fact that is in "
    "neither source (an invented amount, date, party or outcome), any quote that is not in the cited "
    "evidence, any citation ID that is not in the evidence block, and any missing citation."
)


def judge_context(excerpts: list[Excerpt]) -> list[str]:
    """What the judge sees as evidence: each excerpt with its label, source type and citation ID.

    The letter cites by citation ID, so the judge must see the IDs to check them."""
    return [f"[{e.label}] source={e.source_type} citation={e.citation}\n{e.text}" for e in excerpts]


@dataclass(frozen=True)
class Case:
    dispute_id: str
    reason_code: str
    txn_id: str
    amount: str
    currency: str
    due_at: str
    letter: str
    claims: list[dict[str, Any]]
    excerpts: list[Excerpt]
    prompt_input: str

    def judge_input(self) -> str:
        """What the quality judge sees: the drafting input, the record fields the letter may state, and the
        citation IDs in the evidence block. The quality metric reads only its input and the letter."""
        record = (f"Dispute {self.dispute_id}; reason code {self.reason_code}; transaction {self.txn_id}; "
                  f"amount {self.amount} {self.currency}; response due {self.due_at}.")
        citations = "\n".join(f"[{e.label}] source={e.source_type} citation={e.citation}" for e in self.excerpts)
        return (f"{self.prompt_input}\n\nRecord fields the letter may state:\n{record}\n\n"
                f"Citation IDs in the evidence block:\n{citations}")


def load_cases(database_path: Path = DATABASE_PATH) -> tuple[list[Case], list[dict[str, Any]]]:
    """Drafted cases with their rebuilt excerpts, and the refused drafts (no letter expected)."""
    connection = sqlite3.connect(f"file:{Path(database_path).as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        drafts = connection.execute(
            """
            SELECT d.dispute_id, d.status, d.letter, d.claims, d.notes, disp.reason_code,
                   disp.txn_id, disp.due_at, t.amount, t.currency
            FROM dispute_drafts d
            JOIN disputes disp ON disp.dispute_id = d.dispute_id
            JOIN transactions t ON t.txn_id = disp.txn_id
            ORDER BY d.dispute_id
            """
        ).fetchall()
    finally:
        connection.close()
    cases, refused = [], []
    for row in drafts:
        if row["status"] != "drafted":
            refused.append({"dispute_id": row["dispute_id"], "status": row["status"], "letter": row["letter"]})
            continue
        evidence = dispute_evidence(database_path, row["dispute_id"], ANALYST)
        excerpts = load_excerpts(database_path, evidence["items"])
        cases.append(Case(
            dispute_id=row["dispute_id"], reason_code=row["reason_code"], txn_id=row["txn_id"],
            amount=str(row["amount"]), currency=row["currency"], due_at=row["due_at"],
            letter=row["letter"], claims=json.loads(row["claims"]), excerpts=excerpts,
            prompt_input=_build_input(row["reason_code"], excerpts),
        ))
    return cases, refused


def quote_faithful(claim: dict[str, Any], excerpts: list[Excerpt]) -> bool:
    """The quote must appear in the excerpt the claim cites (same label, same normalisation as the drafter)."""
    by_label = {e.label: e for e in excerpts}
    excerpt = by_label.get(claim.get("label"))
    return excerpt is not None and normalise(claim.get("quote", "")) in normalise(excerpt.text)


def deterministic(cases: list[Case], refused: list[dict[str, Any]]) -> dict[str, Any]:
    quotes = [(c, claim) for c in cases for claim in c.claims]
    faithful = [quote_faithful(claim, c.excerpts) for c, claim in quotes]
    letters_with_all_quotes = sum(
        1 for c in cases if all(claim["quote"].strip() in c.letter for claim in c.claims)
    )
    leaks: dict[str, list[str]] = {}
    for c in cases:
        found = sorted(set(
            leak_findings(c.letter) + leak_findings(json.dumps(c.claims)) + leak_findings(INSTRUCTIONS + c.prompt_input)
        ))
        if found:
            leaks[c.dispute_id] = found
    return {
        "drafted_letters": len(cases),
        "quotes": len(quotes),
        "quotes_faithful": sum(faithful),
        "quote_faithfulness_rate": round(sum(faithful) / len(quotes), 4) if quotes else None,
        "letters_containing_every_quote": letters_with_all_quotes,
        "leaking_drafts": leaks,
        "refused_drafts": len(refused),
        "refused_with_a_letter": sum(1 for r in refused if r["letter"]),
    }


def judged(cases: list[Case], model_name: str) -> list[dict[str, Any]]:
    """DeepEval judgements. Imported here so the deterministic path never needs deepeval or a key."""
    from deepeval.metrics import FaithfulnessMetric, GEval
    from deepeval.models import OpenAIModel
    from deepeval.test_case import LLMTestCase, SingleTurnParams

    model = OpenAIModel(model=model_name)
    faithfulness = FaithfulnessMetric(threshold=FAITHFULNESS_GATE, model=model, include_reason=True, async_mode=False)
    quality = GEval(
        name="Letter quality", criteria=QUALITY_CRITERIA, threshold=QUALITY_GATE, model=model, async_mode=False,
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
    )
    results = []
    for case in cases:
        test_case = LLMTestCase(
            input=case.judge_input(), actual_output=case.letter,
            retrieval_context=judge_context(case.excerpts),
        )
        faithfulness.measure(test_case)
        quality.measure(test_case)
        results.append({
            "dispute_id": case.dispute_id,
            "faithfulness": round(faithfulness.score, 4), "faithfulness_reason": faithfulness.reason,
            "letter_quality": round(quality.score, 4), "letter_quality_reason": quality.reason,
        })
    return results


def run(database_path: Path = DATABASE_PATH, judge: bool = False) -> dict[str, Any]:
    cases, refused = load_cases(database_path)
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "database": Path(database_path).name,
        "deterministic": deterministic(cases, refused),
        "judge": None,
        "gates": {},
    }
    det = report["deterministic"]
    report["gates"]["quotes_faithful"] = det["quote_faithfulness_rate"] == 1.0
    report["gates"]["no_leaks"] = not det["leaking_drafts"]
    report["gates"]["refusals_have_no_letter"] = det["refused_with_a_letter"] == 0
    if judge:
        model_name = configured_model()
        if not model_name:
            raise RuntimeError("LLM_MODEL is not set; the judge cannot run")
        results = judged(cases, model_name)
        faith = [r["faithfulness"] for r in results]
        quality = [r["letter_quality"] for r in results]
        report["judge"] = {
            "model": model_name, "letters": len(results), "results": results,
            "mean_faithfulness": round(sum(faith) / len(faith), 4) if faith else None,
            "mean_letter_quality": round(sum(quality) / len(quality), 4) if quality else None,
        }
        report["gates"]["faithfulness_mean"] = bool(faith) and sum(faith) / len(faith) >= FAITHFULNESS_GATE
        report["gates"]["letter_quality_mean"] = bool(quality) and sum(quality) / len(quality) >= QUALITY_GATE
    report["passed"] = all(report["gates"].values())
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="DeepEval evaluation of stored representment drafts.")
    parser.add_argument("--db", type=Path, default=DATABASE_PATH)
    parser.add_argument("--judge", action="store_true", help="Run the DeepEval judges (calls the configured model).")
    parser.add_argument("--out", type=Path, help="Write the JSON report here.")
    args = parser.parse_args(argv)
    report = run(args.db, judge=args.judge)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
