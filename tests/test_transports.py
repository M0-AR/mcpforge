import http.client
import io
import json
import socket

from mcpforge import __version__
from mcpforge.protocol import (
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
    PROTOCOL_VERSION,
    McpServerCore,
)
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.stdio_server import serve_stdio
from mcpforge.tools import build_catalog
from mcpforge.upstream import UpstreamResponse


def json_upstream(value):
    raw = json.dumps(value).encode("utf-8")
    return UpstreamResponse(
        status=200,
        reason="OK",
        headers={"Content-Type": "application/json"},
        body=raw,
        text=raw.decode("utf-8"),
        content_type="application/json",
        is_json=True,
        json_value=value,
        json_error=None,
        truncated=False,
        is_text=True,
        url="https://api.example.com/v1/widgets",
    )


def rpc(method, params=None, request_id=1, version=PROTOCOL_VERSION, include_meta=True):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    body = dict(params or {})
    if include_meta:
        body["_meta"] = {
            META_PROTOCOL_VERSION: version,
            META_CLIENT_INFO: {"name": "transport-tests", "version": "1.0"},
            META_CLIENT_CAPABILITIES: {},
        }
    message["params"] = body
    return message


def http_request(runtime, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", runtime.port, timeout=5)
    request_headers = dict(headers or {})
    if body is not None and not isinstance(body, (bytes, str)):
        body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    connection.request(method, path, body=body, headers=request_headers)
    response = connection.getresponse()
    raw = response.read()
    response_headers = {key.lower(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    return status, response_headers, raw


def raw_http(port, payload):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(payload)
    sock.shutdown(socket.SHUT_WR)
    chunks = []
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
    sock.close()
    response = b"".join(chunks)
    head, _, body = response.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    status = int(lines[0].split(b" ", 2)[1])
    headers = {}
    for line in lines[1:]:
        key, _, value = line.partition(b":")
        headers[key.decode("latin-1").strip().lower()] = value.decode("latin-1").strip()
    return status, headers, body


def post_rpc(runtime, method, params=None, request_id=1, **kwargs):
    return http_request(
        runtime,
        "POST",
        "/mcp",
        rpc(method, params, request_id, **kwargs),
        {"Content-Type": "application/json"},
    )


def test_stdio_jsonl_protocol_and_error_replies(example_spec_path):
    spec, base = normalize_spec(load_spec(example_spec_path))
    catalog = build_catalog(spec, base)
    calls = []

    def caller(binding, arguments):
        calls.append((binding.name, arguments))
        return json_upstream({"widgets": []})

    core = McpServerCore(catalog, caller)
    meta = {
        META_PROTOCOL_VERSION: PROTOCOL_VERSION,
        META_CLIENT_INFO: {"name": "stdio-test", "version": "1"},
        META_CLIENT_CAPABILITIES: {},
    }
    lines = [
        b"",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}}).encode(),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            }
        ).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": meta}}).encode(),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_widgets", "arguments": {}, "_meta": meta},
            }
        ).encode(),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode(),
        b"{not json",
        json.dumps([{"jsonrpc": "2.0", "id": 99, "method": "ping"}]).encode(),
        b"\xff\xfe",
        b'"hello"',
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "missing/method"}).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode(),
    ]
    input_stream = io.BytesIO(b"\n".join(lines) + b"\n")
    output_stream = io.BytesIO()
    assert serve_stdio(core, input_stream, output_stream) == 0
    raw_output = output_stream.getvalue()
    assert raw_output.endswith(b"\n")
    replies = [json.loads(line) for line in raw_output.splitlines()]
    assert len(replies) == 10
    assert replies[0]["id"] == 1
    assert replies[0]["result"]["resultType"] == "complete"

    assert replies[1]["result"]["protocolVersion"] == "2024-11-05"
    assert [tool["name"] for tool in replies[2]["result"]["tools"]] == [
        "list_widgets",
        "create_widget",
        "get_widget",
        "update_widget",
        "delete_widget",
    ]
    assert replies[3]["result"]["isError"] is False
    assert replies[3]["result"]["structuredContent"] == {"widgets": []}
    assert calls == [("list_widgets", {})]

    assert replies[4]["id"] is None and replies[4]["error"]["code"] == -32700
    assert replies[5]["id"] is None and replies[5]["error"]["code"] == -32600
    assert "batch" in replies[5]["error"]["message"]
    assert replies[6]["error"]["code"] == -32700
    assert "invalid UTF-8" in replies[6]["error"]["message"]
    assert replies[7]["id"] is None and replies[7]["error"]["code"] == -32600
    assert replies[8]["id"] == 6 and replies[8]["error"]["code"] == -32601
    assert replies[9]["id"] == 7 and replies[9]["result"] == {}


def test_stdio_empty_input_and_unexpected_dispatch_error(example_spec_path, capsys):
    spec, base = normalize_spec(load_spec(example_spec_path))
    catalog = build_catalog(spec, base)
    core = McpServerCore(catalog, lambda binding, arguments: json_upstream({"widgets": []}))
    empty_output = io.BytesIO()
    assert serve_stdio(core, io.BytesIO(b""), empty_output) == 0
    assert empty_output.getvalue() == b""

    def boom(message):
        raise RuntimeError("secret internals")

    core.dispatch = boom
    output = io.BytesIO()
    assert serve_stdio(core, io.BytesIO(b'{"jsonrpc":"2.0","id":9,"method":"ping"}\n'), output) == 0
    reply = json.loads(output.getvalue())
    assert reply["id"] == 9
    assert reply["error"] == {"code": -32603, "message": "Internal error"}
    captured = capsys.readouterr()
    assert "unexpected stdio dispatch error" in captured.err
    assert "Traceback" in captured.err


def test_http_health_headers_and_routing(start_mcp_server):
    runtime = start_mcp_server()
    status, headers, raw = http_request(runtime, "GET", "/healthz")
    assert status == 200
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["content-type"] == "application/json; charset=utf-8"
    payload = json.loads(raw)
    assert payload == {
        "status": "ok",
        "name": "widgets-api",
        "version": "1.0.0",
        "server_version": __version__,
        "protocol": PROTOCOL_VERSION,
    }
    status, headers, raw = http_request(runtime, "GET", "/healthz?probe=1")
    assert status == 200 and json.loads(raw)["status"] == "ok"

    status, headers, raw = http_request(runtime, "HEAD", "/healthz")
    assert status == 200 and raw == b""
    assert headers["content-length"] == "0"
    assert headers["content-type"] == "application/json; charset=utf-8"

    for method in ("GET", "PUT", "DELETE", "PATCH", "HEAD"):
        status, headers, raw = http_request(runtime, method, "/mcp")
        assert status == 405
        assert headers["allow"] == "POST"
        if method == "HEAD":
            assert raw == b""
        else:
            assert json.loads(raw) == {"error": "method not allowed; use POST"}

    status, headers, raw = http_request(runtime, "POST", "/other", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert status == 404 and json.loads(raw) == {"error": "not found"}
    status, headers, raw = http_request(runtime, "GET", "/other")
    assert status == 404 and json.loads(raw) == {"error": "not found"}
    status, headers, raw = http_request(runtime, "HEAD", "/other")
    assert status == 404 and raw == b""
    status, headers, raw = http_request(runtime, "POST", "/mcp/", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert status == 404

    custom = start_mcp_server(mcp_path="api/custom/")
    assert custom.url.endswith("/api/custom")
    status, headers, raw = http_request(
        custom, "POST", "/api/custom", rpc("server/discover"), {"Content-Type": "application/json"}
    )
    assert status == 200
    assert json.loads(raw)["result"]["resultType"] == "complete"
    status, _, _ = http_request(custom, "POST", "/mcp", rpc("ping"), {"Content-Type": "application/json"})
    assert status == 404
    status, headers, _ = http_request(custom, "GET", "/api/custom")
    assert status == 405 and headers["allow"] == "POST"


def test_http_mcp_status_codes_validation_and_limits(start_mcp_server):
    calls = []

    def caller(binding, arguments):
        calls.append((binding.name, arguments))
        return json_upstream({"widgets": []})

    runtime = start_mcp_server(caller=caller)
    headers = {"Content-Type": "application/json"}
    status, response_headers, raw = post_rpc(runtime, "server/discover")
    assert status == 200
    assert response_headers["cache-control"] == "no-store"
    assert response_headers["x-content-type-options"] == "nosniff"
    assert response_headers["content-type"] == "application/json; charset=utf-8"
    assert json.loads(raw)["result"]["resultType"] == "complete"

    status, _, raw = post_rpc(runtime, "tools/list", request_id=2)
    assert status == 200 and len(json.loads(raw)["result"]["tools"]) == 5

    status, _, raw = post_rpc(
        runtime, "tools/call", {"name": "list_widgets", "arguments": {}}, request_id=3
    )
    assert status == 200
    result = json.loads(raw)["result"]
    assert result["isError"] is False and result["structuredContent"] == {"widgets": []}
    assert calls == [("list_widgets", {})]

    status, _, raw = post_rpc(runtime, "missing/method", request_id=4)
    assert status == 200
    assert json.loads(raw)["error"]["code"] == -32601

    status, _, raw = post_rpc(
        runtime, "tools/call", {"name": "unknown_tool", "arguments": {}}, request_id=5
    )
    assert status == 200
    assert json.loads(raw)["error"]["code"] == -32602

    status, _, raw = http_request(
        runtime, "POST", "/mcp", {"jsonrpc": "2.0", "id": 21, "method": 5}, headers
    )
    assert status == 400
    payload = json.loads(raw)
    assert payload["id"] == 21 and payload["error"]["code"] == -32600

    status, _, raw = post_rpc(runtime, "server/discover", version="1999-01-01", request_id=22)
    assert status == 400
    payload = json.loads(raw)
    assert payload["id"] == 22
    assert payload["error"]["code"] == -32022
    assert PROTOCOL_VERSION in payload["error"]["data"]["supported"]

    status, _, raw = http_request(runtime, "POST", "/mcp", b"{broken", headers)
    assert status == 400
    payload = json.loads(raw)
    assert payload["id"] is None and payload["error"]["code"] == -32700

    status, _, raw = http_request(runtime, "POST", "/mcp", b"", headers)
    assert status == 400
    payload = json.loads(raw)
    assert payload["error"]["code"] == -32700 and "empty body" in payload["error"]["message"]

    status, _, raw = http_request(runtime, "POST", "/mcp", b"\xff\xfe", headers)
    assert status == 400
    payload = json.loads(raw)
    assert payload["error"]["code"] == -32700 and "UTF-8" in payload["error"]["message"]

    status, _, raw = http_request(
        runtime, "POST", "/mcp", [{"jsonrpc": "2.0", "id": 1, "method": "ping"}], headers
    )
    assert status == 400
    payload = json.loads(raw)
    assert payload["error"]["code"] == -32600 and "batch" in payload["error"]["message"]

    status, _, raw = http_request(
        runtime,
        "POST",
        "/mcp",
        rpc("server/discover"),
        {"Content-Type": "application/json; charset=utf-8"},
    )
    assert status == 200 and json.loads(raw)["result"]["resultType"] == "complete"

    status, _, raw = http_request(runtime, "POST", "/mcp", rpc("ping"), {"Content-Type": "text/plain"})
    assert status == 415 and json.loads(raw) == {"error": "Content-Type must be application/json"}

    before_calls = len(calls)
    notification = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "list_widgets"}}
    status, _, raw = http_request(runtime, "POST", "/mcp", notification, headers)
    assert status == 202 and raw == b""
    assert len(calls) == before_calls

    status, response_headers, raw = raw_http(
        runtime.port,
        b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        b"Connection: close\r\n\r\n{}",
    )
    assert status == 411
    assert json.loads(raw) == {"error": "Content-Length header is required"}
    assert response_headers["connection"].lower() == "close"

    status, _, raw = raw_http(
        runtime.port,
        b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        b"Content-Length: nope\r\nConnection: close\r\n\r\n{}",
    )
    assert status == 400 and json.loads(raw) == {"error": "invalid Content-Length"}

    status, _, raw = raw_http(
        runtime.port,
        b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        b"Content-Length: -1\r\nConnection: close\r\n\r\n",
    )
    assert status == 400 and json.loads(raw) == {"error": "invalid Content-Length"}

    status, _, raw = raw_http(
        runtime.port,
        b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        b"Content-Length: 100\r\nConnection: close\r\n\r\n{}",
    )
    assert status == 400
    payload = json.loads(raw)
    assert payload["error"]["code"] == -32700 and "incomplete" in payload["error"]["message"]

    small = start_mcp_server(max_request_bytes=20)
    status, response_headers, raw = http_request(
        small,
        "POST",
        "/mcp",
        rpc("server/discover"),
        {"Content-Type": "application/json", "Connection": "close"},
    )
    assert status == 413
    assert json.loads(raw) == {"error": "request body too large"}
    assert response_headers["connection"].lower() == "close"


def test_http_bearer_auth_and_cors(start_mcp_server):
    runtime = start_mcp_server(token="s3cret", allowed_origins=("https://app.example.com",))
    body = rpc("server/discover")
    status, headers, raw = http_request(
        runtime, "POST", "/mcp", body, {"Content-Type": "application/json"}
    )
    assert status == 401
    assert headers["www-authenticate"] == 'Bearer realm="mcpforge"'
    assert json.loads(raw) == {"error": "unauthorized"}

    for authorization in ("Bearer wrong", "Basic s3cret", "Bearer", "s3cret", "Bearer s3cret "):
        status, headers, raw = http_request(
            runtime,
            "POST",
            "/mcp",
            body,
            {"Content-Type": "application/json", "Authorization": authorization},
        )
        assert status == 401
        assert headers["www-authenticate"] == 'Bearer realm="mcpforge"'

    status, headers, raw = http_request(
        runtime,
        "POST",
        "/mcp",
        body,
        {
            "Content-Type": "application/json",
            "Authorization": "bearer s3cret",
            "Origin": "https://app.example.com",
        },
    )
    assert status == 200
    assert headers["access-control-allow-origin"] == "https://app.example.com"
    assert "Origin" in headers["vary"]
    assert json.loads(raw)["result"]["resultType"] == "complete"

    status, headers, raw = http_request(
        runtime,
        "POST",
        "/mcp",
        body,
        {
            "Content-Type": "application/json",
            "Authorization": "Bearer s3cret",
            "Origin": "https://evil.example.com",
        },
    )
    assert status == 403
    assert "access-control-allow-origin" not in headers
    assert json.loads(raw) == {"error": "origin not allowed"}

    status, headers, raw = http_request(
        runtime, "OPTIONS", "/mcp", headers={"Origin": "https://app.example.com"}
    )
    assert status == 204 and raw == b""
    assert headers["access-control-allow-origin"] == "https://app.example.com"
    assert headers["access-control-allow-methods"] == "POST, OPTIONS"
    assert headers["access-control-allow-headers"] == "Content-Type, Authorization, MCP-Protocol-Version"
    assert headers["access-control-max-age"] == "600"
    assert headers["content-length"] == "0"
    assert "Origin" in headers["vary"]

    status, headers, _ = http_request(
        runtime, "OPTIONS", "/mcp", headers={"Origin": "https://evil.example.com"}
    )
    assert status == 403 and "access-control-allow-origin" not in headers

    status, _, raw = http_request(runtime, "GET", "/healthz")
    assert status == 200

    open_runtime = start_mcp_server()
    status, _, raw = http_request(
        open_runtime,
        "POST",
        "/mcp",
        body,
        {"Content-Type": "application/json", "Origin": "https://evil.example.com"},
    )
    assert status == 403 and json.loads(raw) == {"error": "origin not allowed"}
    status, _, raw = http_request(open_runtime, "GET", "/healthz", headers={"Origin": "https://evil.example.com"})
    assert status == 403
    status, _, raw = http_request(open_runtime, "OPTIONS", "/mcp")
    assert status == 404
    status, _, raw = http_request(open_runtime, "OPTIONS", "/mcp", headers={"Origin": "https://evil.example.com"})
    assert status == 403


def test_http_dispatch_exception_returns_jsonrpc_internal_error(start_mcp_server):
    runtime = start_mcp_server()

    def boom(message):
        raise RuntimeError("secret internals")

    runtime.core.dispatch = boom
    status, headers, raw = http_request(
        runtime,
        "POST",
        "/mcp",
        {"jsonrpc": "2.0", "id": "req-1", "method": "ping"},
        {"Content-Type": "application/json"},
    )
    assert status == 500
    assert headers["content-type"] == "application/json; charset=utf-8"
    payload = json.loads(raw)
    assert payload == {
        "jsonrpc": "2.0",
        "id": "req-1",
        "error": {"code": -32603, "message": "Internal error"},
    }
    assert b"secret internals" not in raw

    runtime.core.dispatch = boom
    status, _, raw = http_request(
        runtime,
        "POST",
        "/mcp",
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
        {"Content-Type": "application/json"},
    )
    assert status == 500
    assert json.loads(raw)["id"] is None
