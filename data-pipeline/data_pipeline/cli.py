"""Command line for the copilot data pipeline.

    python -m data_pipeline build [--force]   prepare the database, then load live events
    python -m data_pipeline sync              load live events only
"""

import argparse
import sys
from typing import Sequence

from .build import prepare_database, sync_live_events


def _build_command(args: argparse.Namespace) -> int:
    result = prepare_database(force=args.force)
    loaded = sync_live_events()
    print(f"Database {result.action}; {loaded} new live events loaded.")
    return 0


def _sync_command(args: argparse.Namespace) -> int:
    loaded = sync_live_events()
    print(f"{loaded} new live events loaded.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_pipeline",
        description="Build the copilot database from the seed and load live events.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser_ = subparsers.add_parser("build", help="Prepare the database and sync live events.")
    build_parser_.add_argument(
        "--force", action="store_true", help="Rebuild the database even if it matches the seed."
    )
    build_parser_.set_defaults(handler=_build_command)
    sync_parser = subparsers.add_parser("sync", help="Load new live events into the database.")
    sync_parser.set_defaults(handler=_sync_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_pipeline: {error}", file=sys.stderr)
        return 2
