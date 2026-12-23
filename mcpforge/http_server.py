from __future__ import annotations

import hmac
import json
import ssl
import sys
import traceback
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import __version__
from .protocol import McpServerCore, error_response

DEFAULT_MAX_REQUEST_BYTES = 1024 * 1024
HTTP_PARSE_ERROR_CODES = {-32700, -32600, -32022}


@dataclass
class HttpServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    mcp_path: str = "/mcp"
    token: str | None = None
    allowed_origins: tuple[str, ...] = ()
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES
    tls_cert: str | None = None
    tls_key: str | None = None
    quiet: bool = True

    def normalized_path(self) -> str:
        path = self.mcp_path or "/mcp"
        if not path.startswith("/"):
            path = "/" + path
        if len(path) > 1:
            path = path.rstrip("/")
        return path or "/"


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        core: McpServerCore,
        config: HttpServerConfig,
    ):
        self.core = core
        self.config = config
        super().__init__(server_address, McpRequestHandler)
        if config.tls_cert or config.tls_key:
            if not (config.tls_cert and config.tls_key):
                raise ValueError("both tls_cert and tls_key are required")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(config.tls_cert, config.tls_key)
            self.socket = context.wrap_socket(self.socket, server_side=True)


class McpRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "mcpforge"
    sys_version = ""

    @property
    def core(self) -> McpServerCore:
        return self.server.core

    @property
    def config(self) -> HttpServerConfig:
        return self.server.config

    def log_message(self, format: str, *args: Any) -> None:
        if not self.config.quiet:
            sys.stderr.write(
                "%s - %s\n" % (self.address_string(), format % args)
            )

    def _cors_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if origin is None:
            return None
        if origin in self.config.allowed_origins:
            return origin
        return ""

    def _common_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        origin = self._cors_origin()
        if origin:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Vary"] = "Origin"
        if extra:
            headers.update(extra)
        return headers

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: dict[str, str] | None = None,
        *,
        close: bool = False,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = self._common_headers(extra_headers)
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body))
        if close:
            headers["Connection"] = "close"
            self.close_connection = True
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _send_empty(self, status: int, extra_headers: dict[str, str] | None = None) -> None:
        headers = self._common_headers(extra_headers)
        headers["Content-Length"] = "0"
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if origin in self.config.allowed_origins:
            return True
        self._send_json(403, {"error": "origin not allowed"})
        return False

    def _authorized(self) -> bool:
        token = self.config.token
        if not token:
            return True
        header = self.headers.get("Authorization") or ""
        if not header.lower().startswith("bearer "):
            self._challenge()
            return False
        provided = header[7:]
        if not hmac.compare_digest(provided.encode("utf-8"), token.encode("utf-8")):
            self._challenge()
            return False
        return True

    def _challenge(self) -> None:
        self._send_json(
            401,
            {"error": "unauthorized"},
            {"WWW-Authenticate": 'Bearer realm="mcpforge"'},
        )

    def _route_path(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    def _method_not_allowed(self) -> None:
        self._send_json(
            405,
            {"error": "method not allowed; use POST"},
            {"Allow": "POST"},
        )

    def do_POST(self) -> None:
        if not self._origin_allowed():
            return
        if self._route_path() != self.config.normalized_path():
            self._send_json(404, {"error": "not found"})
            return
        if not self._authorized():
            return
        content_length_header = self.headers.get("Content-Length")
        if content_length_header is None:
            self._send_json(411, {"error": "Content-Length header is required"}, close=True)
            return
        try:
            content_length = int(content_length_header)
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"}, close=True)
            return
        if content_length < 0:
            self._send_json(400, {"error": "invalid Content-Length"}, close=True)
            return
        if content_length > self.config.max_request_bytes:
            self._send_json(
                413,
                {"error": "request body too large"},
                close=True,
            )
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._send_json(
                415,
                {"error": "Content-Type must be application/json"},
                close=True,
            )
            return
        try:
            raw_body = self.rfile.read(content_length)
        except (ConnectionResetError, OSError):
            self.close_connection = True
            return
        if len(raw_body) != content_length:
            self._send_json(
                400,
                error_response(None, -32700, "Parse error: incomplete request body"),
                close=True,
            )
            return
        try:
            text = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            self._send_json(
                400,
                error_response(None, -32700, "Parse error: body is not valid UTF-8"),
            )
            return
        if not text.strip():
            self._send_json(400, error_response(None, -32700, "Parse error: empty body"))
            return
        try:
            message = json.loads(text)
        except json.JSONDecodeError as exc:
            self._send_json(
                400,
                error_response(None, -32700, f"Parse error: {exc.msg} at line {exc.lineno} column {exc.colno}"),
            )
            return
        if isinstance(message, list):
            self._send_json(
                400,
                error_response(
                    None, -32600, "Invalid Request: batch requests are not supported"
                ),
            )
            return
        try:
            reply, version_error = self.core.dispatch(message)
        except Exception:
            print("mcpforge: unexpected HTTP dispatch error:", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            request_id = message.get("id") if isinstance(message, dict) else None
            if isinstance(request_id, bool) or not isinstance(
                request_id, (str, int, type(None))
            ):
                request_id = None
            self._send_json(500, error_response(request_id, -32603, "Internal error"))
            return
        if reply is None:
            self._send_empty(202)
            return
        status = 200
        error = reply.get("error")
        if version_error or (isinstance(error, dict) and error.get("code") in HTTP_PARSE_ERROR_CODES):
            status = 400
        self._send_json(status, reply)

    def do_GET(self) -> None:
        if not self._origin_allowed():
            return
        path = self._route_path()
        if path == "/healthz":
            payload = {
                "status": "ok",
                "name": self.core.catalog.name,
                "version": self.core.catalog.version,
                "server_version": __version__,
                "protocol": "2026-07-28",
            }
            self._send_json(200, payload)
            return
        if path == self.config.normalized_path():
            self._method_not_allowed()
            return
        self._send_json(404, {"error": "not found"})

    def do_HEAD(self) -> None:
        path = self._route_path()
        if path == "/healthz":
            self._send_empty(200, {"Content-Type": "application/json; charset=utf-8"})
            return
        if path == self.config.normalized_path():
            self._method_not_allowed()
            return
        self._send_empty(404)

    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.config.allowed_origins:
            self._send_json(403, {"error": "origin not allowed"})
            return
        if not self.config.allowed_origins:
            self._send_json(404, {"error": "not found"})
            return
        self._send_empty(
            204,
            {
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Authorization, MCP-Protocol-Version",
                "Access-Control-Max-Age": "600",
            },
        )

    def do_PUT(self) -> None:
        self._other_method()

    def do_DELETE(self) -> None:
        self._other_method()

    def do_PATCH(self) -> None:
        self._other_method()

    def _other_method(self) -> None:
        if self._route_path() == self.config.normalized_path():
            self._method_not_allowed()
        else:
            self._send_json(404, {"error": "not found"})


def serve_http(core: McpServerCore, config: HttpServerConfig) -> int:
    try:
        server = McpHttpServer((config.host, config.port), core, config)
    except (OSError, ValueError, ssl.SSLError) as exc:
        print(f"mcpforge: could not start HTTP server: {exc}", file=sys.stderr)
        return 2
    scheme = "https" if config.tls_cert else "http"
    host, port = server.server_address[0], server.server_address[1]
    display_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    print(
        f"mcpforge: serving {len(core.catalog.tools)} tools at "
        f"{scheme}://{display_host}:{port}{config.normalized_path()}",
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
