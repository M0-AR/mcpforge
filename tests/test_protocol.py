import base64
import json

from mcpforge.audit import AuditLog, verify_file
from mcpforge.errors import AuditError, UpstreamError
from mcpforge.protocol import (
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
    META_SERVER_INFO,
    PROTOCOL_VERSION,
    SUPPORTED_VERSIONS,
    McpServerCore,
    auth_allowed_for,
)
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.tools import build_catalog
from mcpforge.upstream import AuthConfig, UpstreamResponse


def json_response(value, status=200, reason="OK"):
    raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
    return UpstreamResponse(
        status=status,
        reason=reason,
        headers={"Content-Type": "application/json"},
        body=raw,
        text=raw.decode("utf-8"),
        content_type="application/json",
        is_json=True,
        json_value=value,
        json_error=None,
        truncated=False,
        is_text=True,
        url="https://api.example.com/x",
    )


def text_response(text, status=200, reason="OK", content_type="text/plain", truncated=False):
    body = text.encode("utf-8")
    return UpstreamResponse(
        status=status,
        reason=reason,
        headers={"Content-Type": content_type},
        body=body,
        text=text,
        content_type=content_type,
        is_json=False,
        json_value=None,
        json_error=None,
        truncated=truncated,
        is_text=True,
        url="https://api.example.com/x",
    )


def binary_response(body, status=200, reason="OK", content_type="application/octet-stream", truncated=False):
    return UpstreamResponse(
        status=status,
        reason=reason,
        headers={"Content-Type": content_type},
        body=body,
        text="",
        content_type=content_type,
        is_json=False,
        json_value=None,
        json_error=None,
        truncated=truncated,
        is_text=False,
        url="https://api.example.com/x",
    )


def invalid_json_response(text, error=None, status=200):
    return UpstreamResponse(
        status=status,
        reason="OK",
        headers={"Content-Type": "application/json"},
        body=text.encode("utf-8"),
        text=text,
        content_type="application/json",
        is_json=False,
        json_value=None,
        json_error=error or f"upstream returned invalid JSON: {text[:10]}",
        truncated=False,
        is_text=True,
        url="https://api.example.com/x",
    )


class QueueCaller:
    def __init__(self):
        self.calls = []
        self.responses = []

    def push(self, *items):
        self.responses.extend(items)

    def __call__(self, binding, arguments):
        self.calls.append((binding.name, arguments))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


WIDGETS_SPEC = None


def widgets_catalog(example_spec_path):
    spec, base = normalize_spec(load_spec(example_spec_path))
    return build_catalog(spec, base)


RAW_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Raw API", "version": "1.0.0"},
    "servers": [{"url": "https://api.example.com"}],
    "paths": {
        "/text": {
            "get": {
                "operationId": "textThing",
                "responses": {"200": {"description": "ok", "content": {"text/plain": {"schema": {"type": "string"}}}}},
            }
        },
        "/bytes": {
            "get": {
                "operationId": "bytesThing",
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/json": {
            "get": {
                "operationId": "jsonThing",
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/empty": {
            "get": {
                "operationId": "emptyThing",
                "responses": {"204": {"description": "empty"}},
            }
        },
        "/big": {
            "get": {
                "operationId": "bigThing",
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/bare": {
            "get": {
                "operationId": "bareThing",
                "responses": {"200": {"description": "ok"}},
            }
        },
    },
}


def raw_catalog():
    return build_catalog(RAW_SPEC, "https://api.example.com")


def request(method, params=None, request_id=1, version=PROTOCOL_VERSION, include_meta=True):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    body = dict(params or {})
    if include_meta:
        meta = {}
        if version is not None:
            meta[META_PROTOCOL_VERSION] = version
        meta[META_CLIENT_INFO] = {"name": "pytest", "version": "1.0"}
        meta[META_CLIENT_CAPABILITIES] = {}
        body["_meta"] = meta
    if body or method != "ping":
        message["params"] = body
    return message


def call(core, method, params=None, **kwargs):
    reply, version_error = core.dispatch(request(method, params, **kwargs))
    return reply, version_error


def tool_call(core, name, arguments=None, request_id=1):
    params = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    reply, version_error = call(core, "tools/call", params, request_id=request_id)
    return reply, version_error


def make_widgets_core(example_spec_path, **kwargs):
    caller = QueueCaller()
    core = McpServerCore(widgets_catalog(example_spec_path), caller, **kwargs)
    return core, caller


def make_raw_core(**kwargs):
    caller = QueueCaller()
    core = McpServerCore(raw_catalog(), caller, **kwargs)
    return core, caller


def error_of(reply):
    assert "error" in reply and "result" not in reply
    return reply["error"]


def test_discover_contract(example_spec_path):
    core, _ = make_widgets_core(example_spec_path, list_ttl_ms=1234)
    reply, version_error = call(core, "server/discover")
    assert version_error is False
    assert reply["jsonrpc"] == "2.0"
    assert reply["id"] == 1
    result = reply["result"]
    assert result["resultType"] == "complete"
    assert result["supportedVersions"] == list(SUPPORTED_VERSIONS)
    assert result["supportedVersions"][0] == PROTOCOL_VERSION == "2026-07-28"
    assert set(result["supportedVersions"]) == {
        "2026-07-28",
        "2025-11-25",
        "2025-06-18",
        "2025-03-26",
        "2024-11-05",
    }
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["ttlMs"] == 1234
    assert result["cacheScope"] == "public"
    assert result["_meta"] == {
        META_SERVER_INFO: {"name": "widgets-api", "version": "1.0.0"}
    }
    assert result["instructions"] == core.catalog.instructions
    assert "5" in result["instructions"]

    core.instructions = ""
    reply, _ = call(core, "server/discover")
    assert "instructions" not in reply["result"]
    reply, _ = call(core, "initialize", {"protocolVersion": "2024-11-05"})
    assert "instructions" not in reply["result"]

    reply, _ = call(core, "server/discover", include_meta=False)
    assert reply["result"]["resultType"] == "complete"
    reply, _ = call(core, "server/discover", version="2025-06-18")
    assert reply["result"]["resultType"] == "complete"


def test_unsupported_versions_and_legacy_initialize(example_spec_path):
    core, _ = make_widgets_core(example_spec_path)
    reply, version_error = call(core, "server/discover", version="1900-01-01")
    assert version_error is True
    error = error_of(reply)
    assert error["code"] == -32022
    assert "Unsupported protocol version" in error["message"]
    assert error["data"]["requested"] == "1900-01-01"
    assert error["data"]["supported"] == list(SUPPORTED_VERSIONS)

    reply, version_error = call(core, "tools/list", version="not-a-date")
    assert version_error is True
    assert error_of(reply)["code"] == -32022

    reply, version_error = call(core, "server/discover", version=123)
    assert version_error is False
    assert error_of(reply)["code"] == -32602

    reply, _ = call(core, "initialize", {"protocolVersion": "2024-11-05"}, include_meta=False)
    result = reply["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"] == {"name": "widgets-api", "version": "1.0.0"}
    assert result["instructions"] == core.catalog.instructions

    reply, _ = call(core, "initialize", {}, include_meta=False)
    assert reply["result"]["protocolVersion"] == PROTOCOL_VERSION

    reply, version_error = call(core, "initialize", {"protocolVersion": "1999-01-01"}, include_meta=False)
    assert version_error is True
    assert error_of(reply)["code"] == -32022
    assert error_of(reply)["data"]["requested"] == "1999-01-01"

    reply, _ = call(core, "initialize", {"protocolVersion": 2}, include_meta=False)
    assert error_of(reply)["code"] == -32602

    reply, version_error = call(
        core, "initialize", {"protocolVersion": PROTOCOL_VERSION}, version="1999-01-01"
    )
    assert version_error is True
    assert error_of(reply)["code"] == -32022


def test_message_and_params_validation(example_spec_path):
    core, caller = make_widgets_core(example_spec_path)
    assert core.dispatch("not an object") == (
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
        False,
    )
    reply, err = core.dispatch([request("ping")])
    assert err is False and error_of(reply)["code"] == -32600

    assert core.dispatch({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "list_widgets"}}) == (None, False)
    assert caller.calls == []

    for bad_id in (True, False, [], {}):
        message = request("ping", request_id=bad_id)
        reply, _ = core.dispatch(message)
        assert reply["id"] is None
        assert error_of(reply)["code"] == -32600

    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": None, "method": "ping"})
    assert reply == {"jsonrpc": "2.0", "id": None, "result": {}}

    for bad_envelope in (
        {"jsonrpc": "1.0", "id": 5, "method": "ping"},
        {"id": 5, "method": "ping"},
        {"jsonrpc": "2.0", "id": 5},
        {"jsonrpc": "2.0", "id": 5, "method": ""},
        {"jsonrpc": "2.0", "id": 5, "method": 7},
    ):
        reply, _ = core.dispatch(bad_envelope)
        assert error_of(reply)["code"] == -32600
        assert reply["id"] == 5

    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": "abc", "method": "ping", "params": []})
    assert error_of(reply)["code"] == -32602
    assert reply["id"] == "abc"
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": "abc", "method": "ping", "params": "x"})
    assert error_of(reply)["code"] == -32602
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": "abc", "method": "ping", "params": None})
    assert reply["result"] == {}
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": "abc", "method": "ping", "params": {"_meta": []}})
    assert error_of(reply)["code"] == -32602
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": "abc", "method": "ping", "params": {"_meta": None}})
    assert reply["result"] == {}

    reply, _ = call(core, "does/not/exist")
    assert error_of(reply)["code"] == -32601
    reply, _ = call(core, "ping")
    assert reply == {"jsonrpc": "2.0", "id": 1, "result": {}}
    reply, _ = call(core, "ping", request_id="request-7")
    assert reply["id"] == "request-7"


def test_tools_list_pagination_and_cache_metadata(example_spec_path):
    core, _ = make_widgets_core(example_spec_path, list_page_size=2, list_ttl_ms=777)
    all_names = [tool["name"] for tool in core.catalog.to_mcp_tools()]
    assert all_names == ["list_widgets", "create_widget", "get_widget", "update_widget", "delete_widget"]

    reply, _ = call(core, "tools/list")
    result = reply["result"]
    assert result["resultType"] == "complete"
    assert result["ttlMs"] == 777
    assert result["cacheScope"] == "public"
    assert result["_meta"] == {META_SERVER_INFO: {"name": "widgets-api", "version": "1.0.0"}}
    assert [tool["name"] for tool in result["tools"]] == all_names[:2]
    assert result["nextCursor"] == "2"
    assert result["tools"] == core.catalog.to_mcp_tools()[:2]

    reply, _ = call(core, "tools/list", {"cursor": "2"})
    result = reply["result"]
    assert [tool["name"] for tool in result["tools"]] == all_names[2:4]
    assert result["nextCursor"] == "4"

    reply, _ = call(core, "tools/list", {"cursor": "4"})
    result = reply["result"]
    assert [tool["name"] for tool in result["tools"]] == all_names[4:]
    assert "nextCursor" not in result

    reply, _ = call(core, "tools/list", {"cursor": "99"})
    assert reply["result"]["tools"] == []
    assert "nextCursor" not in reply["result"]

    for bad_cursor in ("abc", "-1", "", " 1", 2, ["2"]):
        reply, _ = call(core, "tools/list", {"cursor": bad_cursor})
        assert error_of(reply)["code"] == -32602
        assert "cursor" in error_of(reply)["message"].lower()


def test_tools_call_request_errors_do_not_call_upstream(example_spec_path, tmp_path):
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    core, caller = make_widgets_core(example_spec_path, audit=audit)
    for params in ({}, {"name": ""}, {"name": 5}, {"name": None}):
        reply, _ = call(core, "tools/call", params)
        assert error_of(reply)["code"] == -32602

    reply, _ = tool_call(core, "missing_tool", {})
    assert error_of(reply)["code"] == -32602
    assert "Unknown tool" in error_of(reply)["message"]

    reply, _ = tool_call(core, "list_widgets", [])
    assert error_of(reply)["code"] == -32602
    assert "arguments" in error_of(reply)["message"]

    assert caller.calls == []
    assert verify_file(str(tmp_path / "audit.jsonl")).entries == 0
    assert (tmp_path / "audit.jsonl").read_text(encoding="utf-8") == ""


def test_tools_call_argument_validation_and_success(example_spec_path, tmp_path):
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    core, caller = make_widgets_core(example_spec_path, audit=audit)

    reply, _ = tool_call(core, "list_widgets", {"limit": 0})
    result = reply["result"]
    assert result["resultType"] == "complete"
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "Invalid arguments for tool 'list_widgets'" in text
    assert "limit" in text and ">= 1" in text
    assert "structuredContent" not in result
    assert result["_meta"] == {META_SERVER_INFO: {"name": "widgets-api", "version": "1.0.0"}}
    assert caller.calls == []

    reply, _ = tool_call(core, "list_widgets", {"bogus": 1})
    assert reply["result"]["isError"] is True
    assert "additional property is not allowed" in reply["result"]["content"][0]["text"]
    assert caller.calls == []

    payload = {"widgets": [{"id": "w1", "name": "Alpha", "color": "red"}]}
    caller.push(json_response(payload))
    reply, _ = tool_call(core, "list_widgets", {"limit": 5})
    result = reply["result"]
    assert result["resultType"] == "complete"
    assert result["isError"] is False
    assert result["structuredContent"] == payload
    assert json.loads(result["content"][0]["text"]) == payload
    assert result["content"][0]["type"] == "text"
    assert result["_meta"] == {META_SERVER_INFO: {"name": "widgets-api", "version": "1.0.0"}}
    assert caller.calls[-1] == ("list_widgets", {"limit": 5})

    caller.push(json_response({"widgets": []}))
    reply, _ = tool_call(core, "list_widgets")
    assert reply["result"]["isError"] is False
    assert caller.calls[-1] == ("list_widgets", {})
    assert reply["result"]["structuredContent"] == {"widgets": []}

    verification = verify_file(str(tmp_path / "audit.jsonl"))
    assert verification.valid is True
    assert verification.entries == 4
    entries = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["ok"] for entry in entries] == [False, False, True, True]
    assert entries[0]["error"] == "invalid_arguments"
    assert entries[1]["error"] == "invalid_arguments"
    assert "error" not in entries[2]
    assert entries[2]["tool"] == "list_widgets"


def test_tools_call_response_failures_and_raw_formats(example_spec_path):
    core, caller = make_widgets_core(example_spec_path)

    caller.push(json_response({"widgets": "nope"}))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    assert "did not match the tool outputSchema" in result["content"][0]["text"]
    assert "widgets" in result["content"][0]["text"]
    assert "structuredContent" not in result

    caller.push(json_response({"error": "missing"}, status=404, reason="Not Found"))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert text.startswith("Upstream API returned HTTP 404 Not Found.")
    assert '"error":"missing"' in text or '"error": "missing"' in text

    caller.push(json_response({"error": "boom"}, status=500, reason="Server Error"))
    reply, _ = tool_call(core, "get_widget", {"id": "w1"})
    assert reply["result"]["isError"] is True
    assert "HTTP 500 Server Error" in reply["result"]["content"][0]["text"]

    caller.push(binary_response(b"\x00\x01", status=500, reason="Server Error"))
    reply, _ = tool_call(core, "get_widget", {"id": "w1"})
    assert "[binary response body: 2 bytes]" in reply["result"]["content"][0]["text"]

    caller.push(text_response("partial", status=500, reason="Server Error", truncated=True))
    reply, _ = tool_call(core, "get_widget", {"id": "w1"})
    text = reply["result"]["content"][0]["text"]
    assert "[body truncated at 7 bytes]" in text

    caller.push(text_response("not json", content_type="text/plain"))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    assert "non-JSON response" in result["content"][0]["text"]
    assert "outputSchema" in result["content"][0]["text"]

    caller.push(invalid_json_response("{not valid", error="upstream returned invalid JSON: bad"))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    assert "upstream returned invalid JSON" in result["content"][0]["text"]
    assert "Response preview" in result["content"][0]["text"]

    caller.push(text_response("x" * 100, truncated=True))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    assert "exceeded the configured limit" in result["content"][0]["text"]
    assert "--max-response-bytes" in result["content"][0]["text"]
    assert "Preview:" in result["content"][0]["text"]

    core_raw, raw_caller = make_raw_core()
    big = {"data": "x" * 20000}
    raw_caller.push(json_response(big))
    reply, _ = tool_call(core_raw, "json_thing", {})
    result = reply["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == big
    assert len(result["content"][0]["text"]) <= 16000
    assert result["content"][0]["text"].endswith("...[output truncated by mcpforge]")

    raw_caller.push(text_response("hello text"))
    reply, _ = tool_call(core_raw, "text_thing", {})
    result = reply["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == "hello text"
    assert "structuredContent" not in result

    raw_caller.push(text_response(""))
    reply, _ = tool_call(core_raw, "empty_thing", {})
    assert reply["result"]["content"][0]["text"] == "(empty response)"

    raw_caller.push(binary_response(b"\x00\x01\xff", content_type="image/png"))
    reply, _ = tool_call(core_raw, "bytes_thing", {})
    result = reply["result"]
    text = result["content"][0]["text"]
    assert result["isError"] is False
    assert "binary response: image/png, 3 bytes, base64" in text
    assert base64.b64encode(b"\x00\x01\xff").decode() in text


def test_tools_call_exceptions_and_audit_failure(example_spec_path, tmp_path, capsys):
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    core, caller = make_widgets_core(example_spec_path, audit=audit)

    caller.push(UpstreamError("connection refused"))
    reply, version_error = tool_call(core, "list_widgets", {})
    assert version_error is False
    result = reply["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "connection refused"

    caller.push(RuntimeError("secret internal details"))
    reply, _ = tool_call(core, "list_widgets", {})
    result = reply["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "Internal error while executing tool 'list_widgets'."
    assert "secret internal details" not in result["content"][0]["text"]
    captured = capsys.readouterr()
    assert "unexpected error while executing tool" in captured.err
    assert "Traceback" in captured.err

    entries = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["error"] for entry in entries] == ["upstream_error", "internal_error:RuntimeError"]
    assert entries[0]["ok"] is False and entries[1]["ok"] is False
    assert verify_file(str(tmp_path / "audit.jsonl")).valid is True

    def failing_record(**kwargs):
        raise AuditError("disk full")

    core.audit.record = failing_record
    caller.push(json_response({"widgets": []}))
    reply, version_error = tool_call(core, "list_widgets", {})
    assert version_error is False
    error = error_of(reply)
    assert error["code"] == -32603
    assert "Audit logging failed" in error["message"]
    assert "disk full" in error["message"]


def security_catalog():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Secure API", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "security": [{"ApiKeyHeader": []}],
        "components": {
            "securitySchemes": {
                "ApiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
                "ApiKeyQuery": {"type": "apiKey", "in": "query", "name": "api_key"},
                "CookieAuth": {"type": "apiKey", "in": "cookie", "name": "sid"},
                "OAuth": {
                    "type": "oauth2",
                    "flows": {"clientCredentials": {"tokenUrl": "https://example.com/token", "scopes": {"read": "r"}}},
                },
                "Basic": {"type": "http", "scheme": "basic"},
                "Unknown": {"type": "mutualTLS"},
            }
        },
        "paths": {
            "/global": {"get": {"operationId": "globalOp", "responses": {"200": {"description": "ok"}}}},
            "/public": {
                "get": {
                    "operationId": "publicOp",
                    "security": [],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/query": {
                "get": {
                    "operationId": "queryOp",
                    "security": [{"ApiKeyQuery": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/both": {
                "get": {
                    "operationId": "bothOp",
                    "security": [{"OAuth": ["read"]}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/either": {
                "get": {
                    "operationId": "eitherOp",
                    "security": [{}, {"ApiKeyQuery": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/cookie": {
                "get": {
                    "operationId": "cookieOp",
                    "security": [{"CookieAuth": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/unknown": {
                "get": {
                    "operationId": "unknownOp",
                    "security": [{"Unknown": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/bare": {
                "get": {
                    "operationId": "bareOp",
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/missing": {
                "get": {
                    "operationId": "missingOp",
                    "security": [{"NotDefined": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    return build_catalog(spec, "https://api.example.com")


def allowed_names(catalog, auth):
    return {
        tool.name
        for tool in catalog.tools
        if auth_allowed_for(tool, catalog, auth)
    }


def test_auth_allowed_for_scopes_credentials_by_scheme():
    catalog = security_catalog()
    assert allowed_names(catalog, None) == set()

    header = AuthConfig("header", "X-API-Key", "secret", "")
    assert allowed_names(catalog, header) == {"global_op", "bare_op", "either_op"}
    assert allowed_names(catalog, AuthConfig("header", "x-api-key", "secret", "")) == {
        "global_op",
        "bare_op",
        "either_op",
    }
    assert allowed_names(catalog, AuthConfig("header", "Authorization", "tok", "Bearer ")) == {
        "both_op",
        "either_op",
    }
    assert allowed_names(catalog, AuthConfig("query", "api_key", "secret", "")) == {
        "query_op",
        "either_op",
    }
    assert allowed_names(catalog, AuthConfig("query", "API_KEY", "secret", "")) == set()
    assert allowed_names(catalog, AuthConfig("cookie", "sid", "secret", "")) == {"cookie_op", "either_op"}
    assert allowed_names(catalog, AuthConfig("header", "Other-Header", "secret", "")) == set()


def test_auth_allowed_for_specs_without_declared_schemes():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "No Schemes", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/open": {"get": {"operationId": "openOp", "responses": {"200": {"description": "ok"}}}},
            "/closed": {
                "get": {
                    "operationId": "closedOp",
                    "security": [],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/optional": {
                "get": {
                    "operationId": "optionalOp",
                    "security": [{}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/unknown": {
                "get": {
                    "operationId": "unknownOp",
                    "security": [{"BigScheme": []}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    catalog = build_catalog(spec, "https://api.example.com")
    auth = AuthConfig("header", "Authorization", "tok", "Bearer ")
    assert allowed_names(catalog, auth) == {"open_op", "optional_op"}
    assert allowed_names(catalog, None) == set()


def test_unadvertised_large_output_schema_is_still_enforced():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Big", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/big": {
                "get": {
                    "operationId": "big",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["id"],
                                        "properties": {
                                            "id": {"type": "integer"},
                                            **{f"f{i}": {"type": "string", "description": "x" * 400} for i in range(200)},
                                        },
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    catalog = build_catalog(spec, "https://api.example.com")
    body = {"id": "not-an-integer"}

    def caller(binding, arguments):
        raw = json.dumps(body).encode()
        return UpstreamResponse(
            status=200, reason="OK", headers={}, body=raw, text=raw.decode(),
            content_type="application/json", is_json=True, json_value=body,
            json_error=None, truncated=False, is_text=True, url="https://api.example.com/big",
        )

    core = McpServerCore(catalog, caller)
    listed, _ = core.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert "outputSchema" not in listed["result"]["tools"][0]
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "big", "arguments": {}}})
    assert reply["result"]["isError"] is True
    assert "did not match the tool outputSchema" in reply["result"]["content"][0]["text"]
    body = {"id": 7}
    reply, _ = core.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "big", "arguments": {}}})
    assert reply["result"]["isError"] is False and reply["result"]["structuredContent"] == {"id": 7}


def test_output_schema_warn_mode_passes_drifting_response_with_warning():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Drift", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/alerts": {
                "get": {
                    "operationId": "alerts",
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {
                        "type": "object", "properties": {"trend": {"type": "string", "enum": ["up", "down"]}}}}}}},
                }
            }
        },
    }
    body = {"trend": None}

    def caller(binding, arguments):
        raw = json.dumps(body).encode()
        return UpstreamResponse(
            status=200, reason="OK", headers={}, body=raw, text=raw.decode(),
            content_type="application/json", is_json=True, json_value=body,
            json_error=None, truncated=False, is_text=True, url="https://api.example.com/alerts",
        )

    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "alerts", "arguments": {}}}
    strict = McpServerCore(build_catalog(spec, "https://api.example.com"), caller)
    assert strict.dispatch(call)[0]["result"]["isError"] is True
    warn = McpServerCore(build_catalog(spec, "https://api.example.com"), caller, output_schema_mode="warn")
    result = warn.dispatch(call)[0]["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == {"trend": None}
    assert result["content"][0]["text"].startswith("[mcpforge warning: this response does not match")
    assert "$.trend" in result["content"][0]["text"]
    try:
        McpServerCore(build_catalog(spec, "https://api.example.com"), caller, output_schema_mode="loose")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown mode accepted")


def test_non_object_json_is_wrapped_in_structured_content():
    # Official MCP clients refuse a structuredContent that is not an object.
    schema = {"type": "array", "items": {"type": "integer"}}
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Lists", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {"/ids": {"get": {"operationId": "ids", "responses": {
            "200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}}}},
    }
    caller = QueueCaller()
    core = McpServerCore(build_catalog(spec, "https://api.example.com"), caller)
    caller.push(json_response([1, 2]))
    result = tool_call(core, "ids", {})[0]["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == {"result": [1, 2]}
    assert json.loads(result["content"][0]["text"]) == [1, 2]
    caller.push(json_response(["x"]))
    assert tool_call(core, "ids", {})[0]["result"]["isError"] is True
