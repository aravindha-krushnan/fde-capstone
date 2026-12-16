"""Command line for the copilot data pipeline.

    python -m data_pipeline build [--force]   prepare the database, then pull live events
    python -m data_pipeline sync              pull live events only
    python -m data_pipeline split [--check]   write the frozen split once, or verify it
    python -m data_pipeline rules [--check]   learn and freeze rules_v1 once, or verify it
    python -m data_pipeline model [--check]   fit and freeze model_v1 once, or verify it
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_pipeline: {error}", file=sys.stderr)
        return 2
