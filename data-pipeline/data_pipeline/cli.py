"""Command line for the copilot data pipeline.

    python -m data_pipeline build [--force]   prepare the database, then pull live events
    python -m data_pipeline sync              pull live events only
    python -m data_pipeline split [--check]   write the frozen split once, or verify it
    python -m data_pipeline rules [--check]   learn and freeze rules_v1 once, or verify it
    python -m data_pipeline model [--check]   fit and freeze model_v2 once, or verify it
    python -m data_pipeline score             score all transactions and write the scores table
    python -m data_pipeline evaluate --split validation|test [--final] [--rerun]
"""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from .build import DATABASE_PATH, SEED_RUN, prepare_database, sync_live_events
from .silver.llamaparse import parse_stored_document


def _sync_message() -> str:
    """Pull live events. A missing generator is reported, not fatal, on build."""
    try:
        return f"{sync_live_events()} new live events loaded."
    except OSError as error:
        return f"live events skipped (generator not reachable: {error})."


def _build_command(args: argparse.Namespace) -> int:
    result = prepare_database(force=args.force)
    print(f"Database {result.action}; {_sync_message()}")
    return 0


def _sync_command(args: argparse.Namespace) -> int:
    print(f"{sync_live_events()} new live events loaded.")
    return 0


def _parse_document_command(args: argparse.Namespace) -> int:
    connection = sqlite3.connect(args.db)
    connection.row_factory = sqlite3.Row
    try:
        markdown = parse_stored_document(
            connection, args.document_id, seed_dir=args.seed_dir
        )
        connection.commit()
    finally:
        connection.close()

    preview = markdown[:600]
    if len(markdown) > len(preview):
        preview += "..."
    print(f"Parsed {args.document_id} to Markdown ({len(markdown)} characters).")
    print(preview)
    return 0


def _split_command(args: argparse.Namespace) -> int:
    from .scoring.split import verify_split, write_split

    if args.check:
        problems = verify_split(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen split verified: hash, seed, coverage, card separation and counts match.")
        return 0
    document = write_split(args.db)
    for name, counts in document["summary"].items():
        print(f"{name}: {counts['rows']} rows, {counts['fraud']} fraud ({counts['fraud_rate']:.1%})")
    print("Split written once. Regenerating it is refused.")
    return 0


def _rules_command(args: argparse.Namespace) -> int:
    from .scoring.rules import verify_rules, write_rules

    if args.check:
        problems = verify_rules(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen rules verified: hash and thresholds re-derive from the training split.")
        return 0
    document = write_rules(args.db)
    for rule in document["rules"]:
        print(
            f"{rule['name']}: fires when {rule['feature']} >= {rule['threshold']} "
            f"(training fire rate {rule['train_fire_rate']:.1%}) -> {rule['reason_code']}"
        )
    print("Rules written once. Regenerating them is refused.")
    return 0


def _model_command(args: argparse.Namespace) -> int:
    from .scoring.model import verify_model, write_model

    if args.check:
        problems = verify_model(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen model verified: hash and parameters re-fit from the training split.")
        return 0
    document = write_model(args.db)
    print(f"C selected on validation: {document['C']} (validation log loss by C: {document['selection']['losses']})")
    print(f"Fitted on {document['train_rows']} training rows ({document['train_fraud']} fraud).")
    print("Model written once. Regenerating it is refused.")
    return 0


def _score_command(args: argparse.Namespace) -> int:
    from .scoring.score import run_score

    result = run_score(args.db)
    print(
        f"Scored {result['rows_scored']} transactions in {result['run_id']} "
        f"({result['model_version']}, {result['rules_version']}): "
        f"{result['rows_written']} new rows written, {result['alerts']} alerts at the 25% budget."
    )
    return 0


def _evaluate_command(args: argparse.Namespace) -> int:
    from .scoring.evaluate import FinalEvaluationAlreadyRun, run_evaluate

    try:
        result = run_evaluate(args.split, final=args.final, rerun=args.rerun, database_path=args.db)
    except FinalEvaluationAlreadyRun as error:
        print(f"REFUSED: {error}")
        return 2
    except ValueError as error:
        print(f"REFUSED: {error}")
        return 1
    headline = result["headline"]
    print(f"Split: {result['split']}  rows {result['rows']}  fraud {result['fraud']}")
    for entry in result["budgets"]:
        marker = "  <- headline" if entry["budget"] == result["headline_budget"] else ""
        print(
            f"  budget {entry['budget']:.0%}: alerts {entry['alerts']:4d}  "
            f"caught {entry['fraud_caught']:3d}/{result['fraud']}  "
            f"precision {entry['precision']:.1%}  recall {entry['recall']:.1%}{marker}"
        )
    print(
        f"Headline at {result['headline_budget']:.0%}: recall {headline['recall']:.1%} "
        f"({headline['fraud_caught']} of {result['fraud']}), precision {headline['precision']:.1%}."
    )
    for ring, counts in result["rings"].items():
        print(f"  {ring}: {counts['in_top_budget']} of {counts['members']} members in the top budget")
    print(
        f"Flagged transactions with at least one reason code: "
        f"{result['flagged_with_reason_code']} of {result['flagged_total']}."
    )
    if "recorded" in result:
        print(f"Test evaluation recorded: {result['recorded']}.")
    return 0


def _links_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import run_write_policy
    from .correlation.policy import verify_policy

    if args.check:
        problems = verify_policy(args.db)
        if problems:
            for problem in problems:
                print(f"PROBLEM: {problem}")
            return 1
        print("Frozen link policy verified: hash and selection re-derive from the training split.")
        return 0
    document = run_write_policy(args.db)
    print(
        f"Candidates evaluated: {document['candidates_evaluated']} "
        f"({document['eligible_candidates']} eligible on training, {document['train_alerts']} training alerts)."
    )
    print(f"Selected: {document['selected']}")
    print(f"Training metrics: {document['selected_metrics']}")
    print("Link policy written once. Regenerating it is refused.")
    return 0


def _correlate_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import run_correlate

    result = run_correlate(args.db)
    print(
        f"Correlated {result['alerts']} alerts into {result['cases']} cases "
        f"({result['cases_written']} new cases, {result['members_written']} new members) in {result['run_id']}."
    )
    return 0


def _evaluate_cases_command(args: argparse.Namespace) -> int:
    from .correlation.evaluate import evaluate_split

    result = evaluate_split(args.split, database_path=args.db)
    metrics = result["metrics"]
    print(f"Split: {result['split']}  alerts {result['alerts']}  policy {result['policy']}")
    print(
        f"Cases {metrics['cases']}: pure ring {metrics['pure_ring_cases']}, "
        f"mixed {metrics['mixed_cases']}, non-ring {metrics['non_ring_cases']}; "
        f"largest {metrics['largest_case']}"
    )
    print(f"Ring recall in pure ring cases: {metrics['ring_recall_pure']:.1%}")
    for ring, counts in metrics["rings"].items():
        status = "recovered" if counts["recovered"] else "MISSED"
        print(
            f"  {ring}: {counts['in_pure_case']} of {counts['alerted_members']} alerted members "
            f"in pure cases ({status})"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_pipeline",
        description="Build the copilot database from the seed and pull live events.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build = subparsers.add_parser("build", help="Prepare the database and pull live events.")
    build.add_argument(
        "--force", action="store_true", help="Rebuild the database even if it matches the seed."
    )
    build.set_defaults(handler=_build_command)
    sync = subparsers.add_parser("sync", help="Pull new live events into the database.")
    sync.set_defaults(handler=_sync_command)
    parse_document = subparsers.add_parser(
        "parse-document",
        help="Parse one stored PDF/image with LlamaParse and save masked Markdown.",
    )
    parse_document.add_argument("document_id", help="Stored document ID, e.g. EVID-000002")
    parse_document.add_argument("--db", type=Path, default=DATABASE_PATH)
    parse_document.add_argument("--seed-dir", type=Path, default=SEED_RUN)
    parse_document.set_defaults(handler=_parse_document_command)
    split = subparsers.add_parser(
        "split",
        help="Write the frozen train/validation/test split once, or verify it with --check.",
    )
    split.add_argument("--db", type=Path, default=DATABASE_PATH)
    split.add_argument("--check", action="store_true", help="Verify the existing split.")
    split.set_defaults(handler=_split_command)
    rules = subparsers.add_parser(
        "rules",
        help="Learn and freeze rules_v1 from the training split once, or verify with --check.",
    )
    rules.add_argument("--db", type=Path, default=DATABASE_PATH)
    rules.add_argument("--check", action="store_true", help="Verify the existing rules.")
    rules.set_defaults(handler=_rules_command)
    model = subparsers.add_parser(
        "model",
        help="Fit and freeze model_v1 on the training split once, or verify it with --check.",
    )
    model.add_argument("--db", type=Path, default=DATABASE_PATH)
    model.add_argument("--check", action="store_true", help="Verify the existing model.")
    model.set_defaults(handler=_model_command)
    score = subparsers.add_parser("score", help="Score every transaction and write the scores table.")
    score.add_argument("--db", type=Path, default=DATABASE_PATH)
    score.set_defaults(handler=_score_command)
    evaluate = subparsers.add_parser(
        "evaluate",
        help="Report precision and recall at several budgets. The test split needs --final.",
    )
    evaluate.add_argument("--split", choices=("validation", "test"), required=True)
    evaluate.add_argument("--final", action="store_true", help="Required for the test split (one-time).")
    evaluate.add_argument("--rerun", action="store_true", help="Allow a second test run; it is logged.")
    evaluate.add_argument("--db", type=Path, default=DATABASE_PATH)
    evaluate.set_defaults(handler=_evaluate_command)
    links = subparsers.add_parser(
        "links",
        help="Select and freeze the link policy on the training split once, or verify it with --check.",
    )
    links.add_argument("--db", type=Path, default=DATABASE_PATH)
    links.add_argument("--check", action="store_true", help="Verify the existing link policy.")
    links.set_defaults(handler=_links_command)
    correlate = subparsers.add_parser("correlate", help="Group alerts into cases and write them.")
    correlate.add_argument("--db", type=Path, default=DATABASE_PATH)
    correlate.set_defaults(handler=_correlate_command)
    evaluate_cases = subparsers.add_parser(
        "evaluate-cases",
        help="Report case and ring metrics for the training or validation split. The test split is not read.",
    )
    evaluate_cases.add_argument("--split", choices=("train", "validation"), required=True)
    evaluate_cases.add_argument("--db", type=Path, default=DATABASE_PATH)
    evaluate_cases.set_defaults(handler=_evaluate_cases_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_pipeline: {error}", file=sys.stderr)
        return 2
