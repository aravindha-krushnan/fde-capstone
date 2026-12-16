"""Standard-library HTTP transport for the copilot API. All logic lives in app.dispatch()."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .app import MAX_BODY_BYTES, SECURITY_HEADERS, Response, dispatch, prepare_schema


class _Handler(BaseHTTPRequestHandler):
    server_version = "CopilotAPI"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def _run(self, method: str) -> None:
        if self.headers.get("Transfer-Encoding"):
            self._send(Response(411, b'{"error": "chunked bodies are not accepted; send Content-Length"}'))
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(Response(400, b'{"error": "invalid Content-Length"}'))
            return
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send(Response(413, b'{"error": "request body too large"}'))
            return
        body = self.rfile.read(length) if length else b""
        response = dispatch(self.server.database_path, method, self.path, dict(self.headers.items()), body)
        self._send(response)

    def _send(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        for name, value in {**SECURITY_HEADERS, **response.headers}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(response.body)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        self._run("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._run("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._run("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._run("DELETE")

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Request lines can carry identifiers and bodies are never logged. The access audit table is the record.
        return


class CopilotServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], database_path: Path):
        self.database_path = database_path
        super().__init__(address, _Handler)


def make_server(database_path: Path, host: str = "127.0.0.1", port: int = 8080) -> CopilotServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("the prototype API binds to loopback only")
    if not database_path.exists():
        raise FileNotFoundError("database not found; run python -m data_pipeline build first")
    prepare_schema(database_path)
    return CopilotServer((host, port), database_path)
