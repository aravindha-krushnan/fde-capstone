import argparse
import json
import random
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .generator import generate_live_transaction, generate_seed
from .profiles import PROFILES
from .storage import (
    initialize_database,
    insert_entities_and_links,
    insert_transaction,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GENERATED_ROOT = PROJECT_ROOT / "data" / "generated"


def _parse_utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Use an ISO-8601 timestamp, for example 2026-12-14T00:00:00Z."
        ) from error
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("Timestamp must include a UTC offset.")
    return parsed.astimezone(timezone.utc)


def _positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Interval must be greater than zero.")
    return parsed


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Count must be greater than zero.")
    return parsed


def _default_run_dir(seed: int) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return GENERATED_ROOT / f"seed-{timestamp}-s{seed}"


def _seed_command(args: argparse.Namespace) -> int:
    output_dir = args.output_dir or _default_run_dir(args.seed)
    as_of = args.as_of or datetime.now(timezone.utc)
    manifest = generate_seed(
        args.profile,
        PROFILES[args.profile],
        output_dir,
        args.seed,
        as_of,
    )
    print(f"Generated seed data at: {output_dir}")
    print(json.dumps(manifest["counts"], indent=2))
    return 0


def _stream_command(args: argparse.Namespace) -> int:
    run_dir: Path = args.run_dir
    database_path = run_dir / "copilot.sqlite3"
    if not database_path.is_file():
        raise FileNotFoundError(f"Seed database not found: {database_path}")
    live_dir = run_dir / "live"
    live_dir.mkdir(parents=True, exist_ok=True)
    output_path = live_dir / "transactions.jsonl"
    rng = random.Random(args.seed)
    connection = initialize_database(database_path)
    written = 0
    stopped_by_user = False
    try:
        with output_path.open("a", encoding="utf-8", newline="\n") as output:
            while args.count is None or written < args.count:
                row = generate_live_transaction(
                    rng, datetime.now(timezone.utc), written
                )
                row["txn_id"] = f"LIVE-{uuid.uuid4().hex}"
                row["idempotency_key"] = row["txn_id"]
                output.write(json.dumps(row, separators=(",", ":")) + "\n")
                output.flush()
                if insert_transaction(connection, row):
                    insert_entities_and_links(connection, [row])
                connection.commit()
                written += 1
                if args.count is None or written < args.count:
                    time.sleep(args.interval_seconds)
    except KeyboardInterrupt:
        stopped_by_user = True
    finally:
        connection.close()
    action = "Stopped after" if stopped_by_user else "Appended"
    print(f"{action} {written} live events at: {output_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data.generator_app",
        description="Generate synthetic copilot seed data or live payment events.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    seed_parser = subparsers.add_parser(
        "seed", help="Generate a linked starter or brief-scale dataset."
    )
    seed_parser.add_argument("--profile", choices=tuple(PROFILES), default="small")
    seed_parser.add_argument("--seed", type=int, default=42)
    seed_parser.add_argument("--as-of", type=_parse_utc)
    seed_parser.add_argument("--output-dir", type=Path)
    seed_parser.set_defaults(handler=_seed_command)

    stream_parser = subparsers.add_parser(
        "stream", help="Generate transaction JSON events into a seed run."
    )
    stream_parser.add_argument("--run-dir", type=Path, required=True)
    stream_parser.add_argument("--count", type=_positive_int)
    stream_parser.add_argument("--interval-seconds", type=_positive_float, default=1.0)
    stream_parser.add_argument("--seed", type=int, default=84)
    stream_parser.set_defaults(handler=_stream_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"data.generator_app: {error}", file=sys.stderr)
        return 2
