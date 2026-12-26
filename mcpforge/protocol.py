from __future__ import annotations

import base64
import json
import sys
import time
import traceback
from typing import Any, Callable

from .audit import AuditError, AuditLog
from .errors import ProtocolVersionError, UpstreamError
from .schema import validate
from .tools import ToolBinding, ToolCatalog
from .upstream import AuthConfig, UpstreamResponse

PROTOCOL_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SUPPORTED_VERSIONS = (PROTOCOL_VERSION, *LEGACY_VERSIONS)
META_PREFIX = "io.modelcontextprotocol/"
META_PROTOCOL_VERSION = META_PREFIX + "protocolVersion"
META_CLIENT_INFO = META_PREFIX + "clientInfo"
META_CLIENT_CAPABILITIES = META_PREFIX + "clientCapabilities"
META_SERVER_INFO = META_PREFIX + "serverInfo"
MAX_TEXT_OUTPUT = 16000
MAX_ERROR_OUTPUT = 4000
MAX_PRETTY_JSON = 16000


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(message)


def error_response(request_id: Any, code: int, message: str, data: Any = None) -> dict:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 40)].rstrip() + "\n...[output truncated by mcpforge]"


def _scheme_matches(scheme: Any, auth: AuthConfig) -> bool:
    if not isinstance(scheme, dict):
        return False
    kind = str(scheme.get("type") or "").lower()
    if kind == "apikey":
        scheme_in = str(scheme.get("in") or "").lower()
        scheme_name = str(scheme.get("name") or "")
        if scheme_in != auth.location:
            return False
        if auth.location == "header":
            return scheme_name.lower() == auth.name.lower()
        return scheme_name == auth.name
    if kind in ("http", "oauth2", "openidconnect"):
        return auth.location == "header" and auth.name.lower() == "authorization"
    return False


def auth_allowed_for(
    binding: ToolBinding, catalog: ToolCatalog, auth: AuthConfig | None
) -> bool:
    if auth is None:
        return False
    matching = {
        scheme_name
        for scheme_name, scheme in (catalog.security_schemes or {}).items()
        if _scheme_matches(scheme, auth)
    }
    if catalog.security_schemes and not matching:
        return False
    if not matching:
        if binding.security is None:
            return True
        return any(not requirement for requirement in binding.security)
    if binding.security is None:
        return True
    for requirement in binding.security:
        if not requirement:
            return True
        if any(name in requirement for name in matching):
            return True
    return False


class McpServerCore:
    def __init__(
        self,
        catalog: ToolCatalog,
        caller: Callable[[ToolBinding, dict], UpstreamResponse],
        *,
        audit: AuditLog | None = None,
        list_ttl_ms: int = 300000,
        list_page_size: int = 50,
        output_schema_mode: str = "strict",
    ):
        if output_schema_mode not in ("strict", "warn"):
            raise ValueError(f"unknown output_schema_mode: {output_schema_mode!r}")
        self.output_schema_mode = output_schema_mode
        self.catalog = catalog
        self.caller = caller
        self.audit = audit or AuditLog(None)
        self.list_ttl_ms = int(list_ttl_ms)
        self.list_page_size = max(1, int(list_page_size))
        self.instructions = catalog.instructions

    def _server_meta(self) -> dict:
        return {
            META_SERVER_INFO: {
                "name": self.catalog.name,
                "version": self.catalog.version,
            }
        }

    def _discover_result(self) -> dict:
        result: dict[str, Any] = {
            "resultType": "complete",
            "supportedVersions": list(SUPPORTED_VERSIONS),
            "capabilities": {"tools": {"listChanged": False}},
            "ttlMs": self.list_ttl_ms,
            "cacheScope": "public",
            "_meta": self._server_meta(),
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _legacy_initialize(self, version: str) -> dict:
        result: dict[str, Any] = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": self.catalog.name,
                "version": self.catalog.version,
            },
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _list_tools(self, params: dict) -> dict:
        cursor = params.get("cursor")
        offset = 0
        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.isdigit():
                raise JsonRpcError(-32602, "Invalid cursor")
            offset = int(cursor)
        tools = self.catalog.tools
        page = tools[offset : offset + self.list_page_size]
        result: dict[str, Any] = {
            "resultType": "complete",
            "tools": [binding.to_mcp() for binding in page],
            "ttlMs": self.list_ttl_ms,
            "cacheScope": "public",
            "_meta": self._server_meta(),
        }
        next_offset = offset + len(page)
        if page and next_offset < len(tools):
            result["nextCursor"] = str(next_offset)
        return result

    def _tool_error(self, text: str) -> dict:
        return {
            "resultType": "complete",
            "content": [{"type": "text", "text": _truncate(text, MAX_ERROR_OUTPUT)}],
            "isError": True,
            "_meta": self._server_meta(),
        }

    def _tool_success(
        self,
        text: str,
        structured_content: Any = None,
        has_structured: bool = False,
    ) -> dict:
        result: dict[str, Any] = {
            "resultType": "complete",
            "content": [{"type": "text", "text": _truncate(text, MAX_TEXT_OUTPUT)}],
            "isError": False,
            "_meta": self._server_meta(),
        }
        if has_structured:
            # Clients accept only an object here, so any other JSON is wrapped.
            if not isinstance(structured_content, dict):
                structured_content = {"result": structured_content}
            result["structuredContent"] = structured_content
        return result

    def _format_response(
        self, binding: ToolBinding, response: UpstreamResponse
    ) -> tuple[dict, bool, str | None]:
        status = response.status
        if not (200 <= status < 300):
            body_text = response.text if response.is_text else ""
            if not body_text and response.body:
                body_text = f"[binary response body: {len(response.body)} bytes]"
            notice = ""
            if response.truncated:
                notice = f"\n[body truncated at {len(response.body)} bytes]"
            text = f"Upstream API returned HTTP {status}"
            if response.reason:
                text += f" {response.reason}"
            text += "."
            if body_text:
                text += "\n" + body_text
            text += notice
            return self._tool_error(text), False, f"upstream_http_{status}"
        if response.truncated:
            preview = f"\nPreview:\n{_truncate(response.text, 1500)}" if response.text else ""
            return (
                self._tool_error(
                    f"Upstream response exceeded the configured limit and was truncated at "
                    f"{len(response.body)} bytes. Narrow the request (filters, paging) or raise "
                    f"the server's --max-response-bytes.{preview}"
                ),
                False,
                "upstream_truncated",
            )
        if response.json_error:
            preview = f"\nResponse preview:\n{_truncate(response.text, 1500)}" if response.text else ""
            return (
                self._tool_error(f"{response.json_error}{preview}"),
                False,
                "upstream_invalid_json",
            )
        if response.is_json:
            if binding.output_schema is not None:
                errors = validate(
                    response.json_value,
                    binding.output_schema,
                    root=binding.output_schema,
                )
                if errors and self.output_schema_mode == "warn":
                    detail = "\n".join(f"- {item}" for item in errors[:10])
                    try:
                        pretty = json.dumps(response.json_value, ensure_ascii=False, indent=2)
                    except (TypeError, ValueError):
                        pretty = response.text
                    warning = (
                        "[mcpforge warning: this response does not match the API's own response "
                        f"schema; it is passed on unchecked]\n{detail}\n\n"
                    )
                    return (
                        self._tool_success(
                            warning + _truncate(pretty, MAX_PRETTY_JSON),
                            response.json_value,
                            has_structured=True,
                        ),
                        True,
                        None,
                    )
                if errors:
                    detail = "\n".join(f"- {item}" for item in errors[:10])
                    try:
                        preview = json.dumps(response.json_value, ensure_ascii=False, separators=(",", ":"))
                    except (TypeError, ValueError):
                        preview = response.text
                    return (
                        self._tool_error(
                            "Upstream response did not match the tool outputSchema:\n"
                            f"{detail}\nResponse preview:\n{_truncate(preview, 1500)}"
                        ),
                        False,
                        "upstream_output_schema_mismatch",
                    )
            try:
                pretty = json.dumps(response.json_value, ensure_ascii=False, indent=2)
            except (TypeError, ValueError):
                pretty = response.text
            return (
                self._tool_success(
                    _truncate(pretty, MAX_PRETTY_JSON),
                    response.json_value,
                    has_structured=True,
                ),
                True,
                None,
            )
        if binding.output_schema is not None:
            content_type = response.content_type or "unknown"
            return (
                self._tool_error(
                    f"Upstream returned a non-JSON response (Content-Type: {content_type}) "
                    "but this tool declares an outputSchema."
                ),
                False,
                "upstream_non_json",
            )
        if response.is_text:
            text = response.text if response.text else "(empty response)"
            return self._tool_success(text), True, None
        encoded = base64.b64encode(response.body).decode("ascii")
        media_type = response.content_type or "application/octet-stream"
        text = (
            f"[binary response: {media_type}, {len(response.body)} bytes, base64]\n{encoded}"
        )
        return self._tool_success(text), True, None

    def _call_tool(self, params: dict) -> dict:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise JsonRpcError(-32602, "Tool name must be a non-empty string")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise JsonRpcError(-32602, "Tool arguments must be an object")
        binding = self.catalog.get(name)
        if binding is None:
            raise JsonRpcError(-32602, f"Unknown tool: {name}")
        started = time.perf_counter()
        ok = False
        error_summary: str | None = None
        errors = validate(arguments, binding.input_schema, root=binding.input_schema)
        if errors:
            detail = "\n".join(f"- {item}" for item in errors[:10])
            result = self._tool_error(f"Invalid arguments for tool '{name}':\n{detail}")
            error_summary = "invalid_arguments"
        else:
            try:
                response = self.caller(binding, arguments)
            except UpstreamError as exc:
                result = self._tool_error(str(exc))
                error_summary = "upstream_error"
            except Exception as exc:
                print(
                    f"mcpforge: unexpected error while executing tool {name!r}:",
                    file=sys.stderr,
                )
                traceback.print_exc(file=sys.stderr)
                result = self._tool_error(
                    f"Internal error while executing tool '{name}'."
                )
                error_summary = f"internal_error:{type(exc).__name__}"
            else:
                result, ok, error_summary = self._format_response(binding, response)
        duration_ms = (time.perf_counter() - started) * 1000.0
        try:
            self.audit.record(
                tool=name,
                ok=ok,
                duration_ms=duration_ms,
                arguments=arguments,
                error=error_summary,
            )
        except AuditError as exc:
            raise JsonRpcError(-32603, f"Audit logging failed: {exc}") from exc
        return result

    def _method(
        self,
        method: str,
        params: dict,
    ) -> dict:
        if method == "server/discover":
            return self._discover_result()
        if method == "tools/list":
            return self._list_tools(params)
        if method == "tools/call":
            return self._call_tool(params)
        if method == "ping":
            return {}
        if method == "initialize":
            version = params.get("protocolVersion")
            if version is None:
                version = PROTOCOL_VERSION
            if not isinstance(version, str):
                raise JsonRpcError(-32602, "protocolVersion must be a string")
            if version not in SUPPORTED_VERSIONS:
                raise ProtocolVersionError(version, list(SUPPORTED_VERSIONS))
            return self._legacy_initialize(version)
        raise JsonRpcError(-32601, f"Method not found: {method}")

    def _check_requested_version(self, meta: dict) -> None:
        version = meta.get(META_PROTOCOL_VERSION)
        if version is None:
            return
        if not isinstance(version, str):
            raise JsonRpcError(-32602, f"{META_PROTOCOL_VERSION} must be a string")
        if version not in SUPPORTED_VERSIONS:
            raise ProtocolVersionError(version, list(SUPPORTED_VERSIONS))

    def dispatch(self, message: Any) -> tuple[dict | None, bool]:
        if not isinstance(message, dict):
            return error_response(None, -32600, "Invalid Request"), False
        if "id" not in message:
            return None, False
        request_id = message.get("id")
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int, type(None))):
            return error_response(None, -32600, "Invalid Request: invalid id"), False
        if message.get("jsonrpc") != "2.0":
            return error_response(request_id, -32600, "Invalid Request: jsonrpc must be '2.0'"), False
        method = message.get("method")
        if not isinstance(method, str) or not method:
            return error_response(request_id, -32600, "Invalid Request: method must be a non-empty string"), False
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return error_response(request_id, -32602, "Invalid params: params must be an object"), False
        meta = params.get("_meta")
        if meta is None:
            meta = {}
        if not isinstance(meta, dict):
            return error_response(request_id, -32602, "Invalid params: _meta must be an object"), False
        try:
            if method != "initialize":
                self._check_requested_version(meta)
            elif isinstance(meta.get(META_PROTOCOL_VERSION), str) and meta[META_PROTOCOL_VERSION] not in SUPPORTED_VERSIONS:
                raise ProtocolVersionError(meta[META_PROTOCOL_VERSION], list(SUPPORTED_VERSIONS))
            result = self._method(method, params)
            return {"jsonrpc": "2.0", "id": request_id, "result": result}, False
        except ProtocolVersionError as exc:
            return (
                error_response(
                    request_id,
                    -32022,
                    "Unsupported protocol version",
                    exc.data(),
                ),
                True,
            )
        except JsonRpcError as exc:
            return error_response(request_id, exc.code, exc.message, exc.data), False
