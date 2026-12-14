"""Command line for the mock-data generator: `python -m data_scripts_generator stream`.

The seed command was retired: the seed in seed_data/ is permanent and is
loaded by the copilot's data pipeline. This project only streams live events.
"""

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .live import DEFAULT_LIVE_DIR, stream_live_transactions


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


def _stream_command(args: argparse.Namespace) -> int:
    result = stream_live_transactions(
        args.live_dir,
        count=args.count,
        interval_seconds=args.interval_seconds,
        seed=args.seed,
    )
    action = "Stopped after" if result.stopped_by_user else "Appended"
    print(f"{action} {result.written} live events at: {result.output_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_scripts_generator",
        description="Stream simulated live payment events for the copilot.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    stream_parser = subparsers.add_parser(
        "stream", help="Append live transaction events to live_data/."
    )
    stream_parser.add_argument("--live-dir", type=Path, default=DEFAULT_LIVE_DIR)
    stream_parser.add_argument("--count", type=_positive_int)
    stream_parser.add_argument("--interval-seconds", type=_positive_float, default=1.0)
    stream_parser.add_argument("--seed", type=int, default=84)
    stream_parser.set_defaults(handler=_stream_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_scripts_generator: {error}", file=sys.stderr)
        return 2
