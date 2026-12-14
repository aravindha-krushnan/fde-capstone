"""HTTP server for live events. Read-only: GET /live/events?after=<offset>.

Response: {"epoch": "...", "next": <offset>, "events": [...]}. The server binds
to 127.0.0.1 by default; it has no authentication and serves synthetic data only.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .live import LiveFeed

LIVE_PATH = "/live/events"


def make_server(feed: LiveFeed, host: str = "127.0.0.1", port: int = 8001) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            parsed = urlparse(self.path)
            if parsed.path != LIVE_PATH:
                self._reply(404, {"error": "not found"})
                return
            raw = parse_qs(parsed.query).get("after", ["0"])[0]
            try:
                after = int(raw)
            except ValueError:
                after = -1
            if after < 0:
                self._reply(400, {"error": "after must be a whole number >= 0"})
                return
            self._reply(200, feed.read_after(after))

        def _reply(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return  # keep the terminal quiet; the stream is the output

    return ThreadingHTTPServer((host, port), Handler)
