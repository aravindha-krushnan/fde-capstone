"""Command line for the mock-data generator.

    python -m data_scripts_generator serve [--port 8001] [--interval-seconds 1]

Starts the live feed and its HTTP server. The copilot pulls events from it.
"""

import argparse
import sys
import threading
from typing import Sequence

from .live import LiveFeed, run_emitter
from .server import make_server

DEFAULT_PORT = 8001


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


def _serve_command(args: argparse.Namespace) -> int:
    feed = LiveFeed(seed=args.seed)
    server = make_server(feed, host=args.host, port=args.port)
    stop = threading.Event()
    emitter = threading.Thread(
        target=run_emitter,
        kwargs={"feed": feed, "interval_seconds": args.interval_seconds,
                "count": args.count, "stop": stop},
        daemon=True,
    )
    emitter.start()
    host, port = server.server_address[:2]
    print(f"Serving live events at http://{host}:{port}/live/events (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_scripts_generator",
        description="Serve simulated live payment events for the copilot.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve", help="Emit live events and serve them over HTTP.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--interval-seconds", type=_positive_float, default=1.0)
    serve.add_argument("--count", type=_positive_int, help="Stop emitting after this many events.")
    serve.add_argument("--seed", type=int, default=84)
    serve.set_defaults(handler=_serve_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"data_scripts_generator: {error}", file=sys.stderr)
        return 2
