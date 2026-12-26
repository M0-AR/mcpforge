from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_SPEC = ROOT / "examples" / "widgets.json"


class _UpstreamServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address):
        super().__init__(address, _Handler)
        self.records: list[dict] = []
        self.cross_url: str = ""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        length = int(raw_length)
        return self.rfile.read(length) if length > 0 else b""

    def _send(self, status: int, body: bytes, content_type: str = "application/json", headers: dict | None = None) -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _json(self, status: int, payload, headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json", headers)

    def _handle(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        body = self._read_body()
        self.server.records.append(
            {
                "method": method,
                "path": parsed.path,
                "query": urllib.parse.parse_qsl(parsed.query, keep_blank_values=True),
                "raw_query": parsed.query,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": body,
            }
        )
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        if path == "/v1/widgets" and method == "GET":
            self._json(
                200,
                {
                    "widgets": [
                        {"id": "w1", "name": "Alpha", "color": "red"},
                        {"id": "w2", "name": "Beta", "color": "blue"},
                    ]
                },
            )
            return
        if path == "/v1/widgets" and method == "POST":
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "invalid json"})
                return
            if not isinstance(data, dict) or not isinstance(data.get("name"), str):
                self._json(400, {"error": "name is required"})
                return
            self._json(201, {"id": "w-new", **data})
            return
        if path.startswith("/v1/widgets/") and method == "GET":
            widget_id = urllib.parse.unquote(path.split("/v1/widgets/", 1)[1])
            self._json(200, {"id": widget_id, "name": "Widget " + widget_id, "color": "green"})
            return
        if path.startswith("/v1/widgets/") and method == "PUT":
            widget_id = urllib.parse.unquote(path.split("/v1/widgets/", 1)[1])
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "invalid json"})
                return
            self._json(200, {"id": widget_id, **(data if isinstance(data, dict) else {})})
            return
        if path.startswith("/v1/widgets/") and method == "DELETE":
            self._send(204, b"", "")
            return
        if path == "/echo" or path.startswith("/echo/"):
            content_type = self.headers.get("Content-Type", "")
            parsed_json = None
            if "json" in content_type and body:
                try:
                    parsed_json = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    parsed_json = None
            self._json(
                200,
                {
                    "method": method,
                    "path": path,
                    "query": urllib.parse.parse_qsl(parsed.query, keep_blank_values=True),
                    "raw_query": parsed.query,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                    "body_text": body.decode("utf-8", "replace"),
                    "json": parsed_json,
                },
            )
            return
        if path == "/redirect":
            self._send(302, b"", "", {"Location": "/echo?redirected=1"})
            return
        if path == "/redirect307":
            self._send(307, b"", "", {"Location": "/echo?redirected=307"})
            return
        if path == "/redirect303":
            self._send(303, b"", "", {"Location": "/echo?redirected=303"})
            return
        if path == "/redirect-cross":
            target = self.server.cross_url or "/echo?cross=missing"
            self._send(302, b"", "", {"Location": target})
            return
        if path == "/redirect-code":
            code = int((query.get("code") or ["302"])[0])
            self._send(code, b"", "", {"Location": "/echo?from=code"})
            return
        if path == "/redirect-relative":
            self._send(301, b"", "", {"Location": "../echo?relative=1"})
            return
        if path == "/redirect-loop":
            self._send(302, b"", "", {"Location": "/redirect-loop"})
            return
        if path == "/redirect-nolocation":
            self._send(302, b"", "")
            return
        if path == "/gzip-only":
            # Like rata.digitraffic.fi: 406 unless the client accepts gzip.
            if "gzip" not in self.headers.get("Accept-Encoding", ""):
                self._send(406, b"Use of gzip compression is required", "text/plain")
                return
            import gzip

            self._send(200, gzip.compress(b'{"compressed": true}'), "application/json", {"Content-Encoding": "gzip"})
            return
        if path == "/badjson":
            self._send(200, b"{not valid", "application/json")
            return
        if path == "/huge":
            self._json(200, {"data": "x" * 2000})
            return
        if path == "/text":
            self._send(200, "hello text".encode("utf-8"), "text/plain; charset=utf-8")
            return
        if path == "/binary":
            self._send(200, b"\x00\x01\x02\xff", "application/octet-stream")
            return
        if path == "/empty":
            self._send(204, b"", "")
            return
        if path == "/error":
            self._json(404, {"error": "missing"})
            return
        if path == "/error-text":
            self._send(500, b"boom", "text/plain")
            return
        if path == "/slow":
            time.sleep(0.4)
            self._json(200, {"slow": True})
            return
        self._json(404, {"error": "no route", "path": path})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_HEAD(self):
        self._handle("HEAD")


class Upstream:
    def __init__(self):
        self.server = _UpstreamServer(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.v1_url = self.base_url + "/v1"

    @property
    def records(self) -> list[dict]:
        return self.server.records

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def upstream():
    server = Upstream()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def upstream2():
    server = Upstream()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def example_spec_path() -> str:
    return str(EXAMPLE_SPEC)


@pytest.fixture
def start_mcp_server(example_spec_path):
    from types import SimpleNamespace

    from mcpforge.audit import AuditLog
    from mcpforge.http_server import HttpServerConfig, McpHttpServer
    from mcpforge.protocol import McpServerCore
    from mcpforge.spec import load_spec, normalize_spec
    from mcpforge.tools import build_catalog

    servers = []

    def start(
        *,
        token=None,
        allowed_origins=(),
        mcp_path="/mcp",
        max_request_bytes=1024 * 1024,
        caller=None,
        core=None,
        list_page_size=50,
        audit=None,
    ):
        if core is None:
            spec, base = normalize_spec(load_spec(example_spec_path))
            catalog = build_catalog(spec, base)
            if caller is None:
                def caller(binding, arguments):
                    raise AssertionError("unexpected upstream call")
            core = McpServerCore(
                catalog,
                caller,
                audit=audit or AuditLog(None),
                list_page_size=list_page_size,
            )
        config = HttpServerConfig(
            host="127.0.0.1",
            port=0,
            mcp_path=mcp_path,
            token=token,
            allowed_origins=tuple(allowed_origins),
            max_request_bytes=max_request_bytes,
            quiet=True,
        )
        server = McpHttpServer(("127.0.0.1", 0), core, config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        servers.append((server, thread))
        return SimpleNamespace(
            host=host,
            port=port,
            url=f"http://{host}:{port}{config.normalized_path()}",
            base_url=f"http://{host}:{port}",
            core=core,
            config=config,
            server=server,
            thread=thread,
        )

    yield start
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def seed_upstream():
    from seed_corpus import FIXED_NOW
    from seed_upstream import SEED_API_KEY, SeedUpstream

    server = SeedUpstream(now=FIXED_NOW, api_key=SEED_API_KEY)
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def seed_spec_path() -> str:
    return str(ROOT / "tests" / "fixtures" / "seed_api.json")


@pytest.fixture
def seed_catalog(seed_upstream, seed_spec_path):
    from mcpforge.spec import load_spec, normalize_spec
    from mcpforge.tools import build_catalog

    spec, base = normalize_spec(load_spec(seed_spec_path), seed_upstream.v1_url)
    return build_catalog(spec, base)


@pytest.fixture
def seed_core(seed_upstream, seed_catalog):
    from mcpforge.audit import AuditLog
    from mcpforge.protocol import McpServerCore, auth_allowed_for
    from mcpforge.upstream import AuthConfig, CallerOptions, execute_tool

    options = CallerOptions(
        allow_http=True,
        allow_private_hosts=True,
        auth=AuthConfig(location="header", name="X-API-Key", value=seed_upstream.api_key or ""),
    )

    def caller(binding, arguments):
        return execute_tool(binding, arguments, options, auth_allowed_for(binding, seed_catalog, options.auth))

    return McpServerCore(seed_catalog, caller, audit=AuditLog(None))
