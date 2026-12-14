"""Command line for the copilot data pipeline.

    python -m data_pipeline build [--force]   prepare the database, then pull live events
    python -m data_pipeline sync              pull live events only
"""

import argparse
import sys
from typing import Sequence

from .build import prepare_database, sync_live_events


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_pipeline: {error}", file=sys.stderr)
        return 2
