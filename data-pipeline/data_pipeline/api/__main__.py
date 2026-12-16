"""Local commands: python -m data_pipeline.api <serve|grant|session|revoke|prepare> ...

Authentication is not built. Principals and sessions are created here by an operator, and the
session ID printed by `session` is the only credential. Treat it like a password.
"""

import argparse
import sys
from pathlib import Path
from typing import Sequence

from ..build import DATABASE_PATH
from ..gateway import store
from .app import prepare_schema
from .server import make_server


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data_pipeline.api", description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE_PATH, help="SQLite database path.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the API and analyst console on loopback.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)

    grant = sub.add_parser("grant", help="Create or update a principal.")
    grant.add_argument("--principal", required=True)
    grant.add_argument("--role", required=True, choices=store.ROLES)
    grant.add_argument("--merchant", help="Merchant scope (merchant_user only).")
    grant.add_argument("--entitlement", action="append", default=[], choices=store.ENTITLEMENTS)

    session = sub.add_parser("session", help="Open a session for an active principal and print its ID.")
    session.add_argument("--principal", required=True)

    revoke = sub.add_parser("revoke", help="Deactivate a principal. Takes effect on the next request.")
    revoke.add_argument("--principal", required=True)

    sub.add_parser("prepare", help="Create the gateway and chat memory tables.")

    args = parser.parse_args(argv)
    if args.command == "serve":
        server = make_server(args.db, args.host, args.port)
        print(f"Copilot API and console on http://{args.host}:{server.server_address[1]}/ (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    if args.command == "grant":
        store.grant_principal(args.db, args.principal, args.role, args.merchant, tuple(args.entitlement))
        print(f"Principal {args.principal} granted role {args.role}.")
        return 0
    if args.command == "session":
        print(store.open_session(args.db, args.principal))
        return 0
    if args.command == "revoke":
        store.revoke_principal(args.db, args.principal)
        print(f"Principal {args.principal} deactivated.")
        return 0
    prepare_schema(args.db)
    print("Tables ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
