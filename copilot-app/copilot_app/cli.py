import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

from data_pipeline.build import DATABASE_PATH, prepare_database, sync_live_events
from data_pipeline.gold.dispute_queue import (
    DEFAULT_WINDOW_HOURS,
    build_queue,
    default_as_of,
    format_table,
    open_readonly,
)

DEFAULT_DB = DATABASE_PATH


def _parse_utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Use an ISO-8601 timestamp, for example 2026-12-14T12:00:00Z."
        ) from error
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("Timestamp must include a UTC offset.")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("Window must not be negative.")
    return parsed


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Limit must be greater than zero.")
    return parsed


def _prepare_default_database(db: Path) -> None:
    """On startup, build or reuse the default database from the permanent seed.

    A database passed with --db is used as-is and is never rebuilt.
    """
    if db.resolve() != DATABASE_PATH.resolve():
        return
    result = prepare_database()
    try:
        message = f"{sync_live_events()} new live events loaded."
    except OSError as error:
        message = f"live events skipped (generator not reachable: {error})."
    print(f"Database {result.action}; {message}", file=sys.stderr)


def _queue_command(args: argparse.Namespace) -> int:
    _prepare_default_database(args.db)
    connection = open_readonly(args.db)
    try:
        as_of = args.as_of or default_as_of(connection)
        rows = build_queue(
            connection,
            as_of=as_of,
            window_hours=args.window_hours,
            limit=args.limit,
        )
    finally:
        connection.close()

    if args.json:
        print(json.dumps({"as_of": as_of.isoformat(), "window_hours": args.window_hours, "disputes": rows}, indent=2))
    else:
        print(f"Open disputes as of {as_of.isoformat()} (demo window: {args.window_hours:g}h)")
        print(format_table(rows) if rows else "No open disputes.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m copilot_app",
        description="Read-only copilot views over the prototype SQLite database.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    queue_parser = subparsers.add_parser(
        "queue", help="Show open disputes ordered by source due date."
    )
    queue_parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    queue_parser.add_argument(
        "--as-of",
        type=_parse_utc,
        help="Reference time. Defaults to the database as_of metadata.",
    )
    queue_parser.add_argument(
        "--window-hours",
        type=_non_negative_float,
        default=DEFAULT_WINDOW_HOURS,
        help="Demo priority window in hours (prototype setting, not a network rule).",
    )
    queue_parser.add_argument("--limit", type=_positive_int)
    queue_parser.add_argument("--json", action="store_true", help="Print JSON.")
    queue_parser.set_defaults(handler=_queue_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"copilot_app: {error}", file=sys.stderr)
        return 2
