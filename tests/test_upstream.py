import socket
import ssl
import urllib.parse

import pytest

import mcpforge.upstream as upstream_module
from mcpforge.errors import UpstreamError
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.tools import build_catalog
from mcpforge.upstream import (
    AuthConfig,
    CallerOptions,
    _build_response,
    _decode_text,
    _is_text_content_type,
    _redact,
    _sanitize_redirect_location,
    _scalar,
    build_request_url,
    execute_tool,
    validate_upstream_url,
)


def local_options(**overrides):
    options = dict(
        allow_http=True,
        allow_private_hosts=True,
        timeout=5.0,
        max_response_bytes=100000,
    )
    options.update(overrides)
    return CallerOptions(**options)


def tool_for(base_url, path="/echo", method="get", parameters=None, request_body=None, responses=None):
    operation = {
        "operationId": "op",
        "responses": responses if responses is not None else {"200": {"description": "ok"}},
    }
    if parameters:
        operation["parameters"] = parameters
    if request_body is not None:
        operation["requestBody"] = request_body
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Test", "version": "1"},
        "servers": [{"url": base_url}],
        "paths": {path: {method: operation}},
    }
    catalog = build_catalog(spec, base_url)
    return catalog.tools[0]


def parse_query(url):
    parsed = urllib.parse.urlsplit(url)
    return parsed, urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)


def test_validate_upstream_url_policy():
    options = CallerOptions()
    assert validate_upstream_url("https://api.example.com/v1", options, resolve_dns=False) == "https://api.example.com/v1"
    with pytest.raises(UpstreamError):
        validate_upstream_url("http://api.example.com/v1", options, resolve_dns=False)
    assert validate_upstream_url(
        "http://api.example.com/v1", CallerOptions(allow_http=True), resolve_dns=False
    ) == "http://api.example.com/v1"
    with pytest.raises(UpstreamError):
        validate_upstream_url("ftp://api.example.com/v1", CallerOptions(allow_http=True), resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://user:pass@api.example.com", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://api.example.com/#frag", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://api.example.com:bad/", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("/relative", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://", options, resolve_dns=False)


def test_validate_upstream_url_private_addresses():
    options = CallerOptions(allow_http=True)
    with pytest.raises(UpstreamError) as info:
        validate_upstream_url("http://127.0.0.1:8000/x", options)
    assert "non-public" in str(info.value)
    assert validate_upstream_url(
        "http://127.0.0.1:8000/x", CallerOptions(allow_http=True, allow_private_hosts=True)
    ) == "http://127.0.0.1:8000/x"
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://localhost/x", options)
    assert validate_upstream_url(
        "https://localhost/x", CallerOptions(allow_private_hosts=True)
    ) == "https://localhost/x"


def test_validate_upstream_url_allow_hosts():
    options = CallerOptions(allow_hosts=("api.example.com", "*.example.org", ".example.net"))
    assert validate_upstream_url("https://api.example.com/x", options, resolve_dns=False)
    assert validate_upstream_url("https://a.example.org/x", options, resolve_dns=False)
    assert validate_upstream_url("https://a.b.example.org/x", options, resolve_dns=False)
    assert validate_upstream_url("https://a.example.net/x", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://example.org/x", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://other.example.com/x", options, resolve_dns=False)
    with pytest.raises(UpstreamError):
        validate_upstream_url("https://example.com/x", options, resolve_dns=False)


def test_build_request_url_serializes_path_query_base_and_auth(upstream):
    parameters = [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
        {"name": "q", "in": "query", "schema": {"type": "string"}},
        {"name": "tags", "in": "query", "style": "form", "explode": True, "schema": {"type": "array", "items": {"type": "string"}}},
        {"name": "csv", "in": "query", "style": "form", "explode": False, "schema": {"type": "array", "items": {"type": "string"}}},
        {"name": "obj", "in": "query", "style": "deepObject", "explode": True, "schema": {"type": "object"}},
        {"name": "space", "in": "query", "style": "spaceDelimited", "explode": False, "schema": {"type": "array", "items": {"type": "string"}}},
        {"name": "pipe", "in": "query", "style": "pipeDelimited", "explode": False, "schema": {"type": "array", "items": {"type": "string"}}},
        {"name": "flag", "in": "query", "allowReserved": True, "schema": {"type": "string"}},
        {"name": "skip", "in": "query", "schema": {"type": "string"}},
    ]
    base = upstream.base_url + "/v1?base=1"
    tool = tool_for(base, "/echo/{id}", parameters=parameters)
    auth = AuthConfig(location="query", name="api_key", value="s3cr3t", prefix="")
    url = build_request_url(
        tool,
        {
            "id": "a/b",
            "q": "hello world",
            "tags": ["a", "b"],
            "csv": ["x", "y"],
            "obj": {"a": "1", "b": "two"},
            "space": ["s1", "s2"],
            "pipe": ["p1", "p2"],
            "flag": "a/b?c=d",
            "skip": None,
        },
        local_options(auth=auth),
        auth_allowed=True,
    )
    parsed, pairs = parse_query(url)
    assert parsed.scheme == "http"
    assert parsed.netloc == urllib.parse.urlsplit(base).netloc
    assert parsed.path == "/v1/echo/a%2Fb"
    assert pairs == [
        ("base", "1"),
        ("q", "hello world"),
        ("tags", "a"),
        ("tags", "b"),
        ("csv", "x,y"),
        ("obj[a]", "1"),
        ("obj[b]", "two"),
        ("space", "s1 s2"),
        ("pipe", "p1|p2"),
        ("flag", "a/b?c=d"),
        ("api_key", "s3cr3t"),
    ]
    no_auth = build_request_url(tool, {"id": "x"}, local_options(auth=auth), auth_allowed=False)
    assert "api_key" not in parse_query(no_auth)[1]


def test_build_request_url_missing_and_style_variants(upstream):
    with pytest.raises(UpstreamError):
        build_request_url(
            tool_for(upstream.base_url, "/echo/{id}", parameters=[{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]),
            {},
            local_options(),
            True,
        )
    label_tool = tool_for(
        upstream.base_url,
        "/echo/{id}",
        parameters=[{"name": "id", "in": "path", "required": True, "style": "label", "explode": False, "schema": {"type": "array", "items": {"type": "string"}}}],
    )
    url = build_request_url(label_tool, {"id": ["a", "b"]}, local_options(), True)
    assert urllib.parse.urlsplit(url).path == "/echo/.a,b"

    matrix_tool = tool_for(
        upstream.base_url,
        "/echo/{id}",
        parameters=[{"name": "id", "in": "path", "required": True, "style": "matrix", "explode": False, "schema": {"type": "object"}}],
    )
    url = build_request_url(matrix_tool, {"id": {"a": "1", "b": "2"}}, local_options(), True)
    assert urllib.parse.urlsplit(url).path == "/echo/;id=a,1,b,2"

    no_base = tool_for("", "/echo")
    with pytest.raises(UpstreamError):
        build_request_url(no_base, {}, local_options(), True)


def test_execute_get_serialization_round_trip(upstream):
    parameters = [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
        {"name": "q", "in": "query", "schema": {"type": "string"}},
        {"name": "tags", "in": "query", "style": "form", "explode": True, "schema": {"type": "array", "items": {"type": "string"}}},
        {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
        {"name": "session", "in": "cookie", "schema": {"type": "string"}},
    ]
    tool = tool_for(upstream.base_url, "/echo/{id}", parameters=parameters)
    response = execute_tool(
        tool,
        {"id": "a/b", "q": "hello world", "tags": ["a", "b"], "X-Trace": "trace-1", "session": "cookie value"},
        local_options(),
    )
    assert response.status == 200
    assert response.is_json is True
    record = upstream.records[-1]
    assert record["method"] == "GET"
    assert record["path"] == "/echo/a%2Fb"
    assert record["query"] == [("q", "hello world"), ("tags", "a"), ("tags", "b")]
    assert record["headers"]["x-trace"] == "trace-1"
    assert record["headers"]["cookie"] == "session=cookie%20value"
    assert response.json_value["path"] == "/echo/a%2Fb"
    assert response.json_value["method"] == "GET"


def test_auth_injection_locations_and_scoping(upstream):
    tool = tool_for(upstream.base_url, "/echo")
    header_opts = local_options(auth=AuthConfig("header", "X-API-Key", "sekret", "Token "))
    execute_tool(tool, {}, header_opts, auth_allowed=True)
    assert upstream.records[-1]["headers"]["x-api-key"] == "Token sekret"
    execute_tool(tool, {}, header_opts, auth_allowed=False)
    assert "x-api-key" not in upstream.records[-1]["headers"]

    query_opts = local_options(auth=AuthConfig("query", "api_key", "s3cr3t", ""))
    execute_tool(tool, {}, query_opts, auth_allowed=True)
    assert upstream.records[-1]["query"] == [("api_key", "s3cr3t")]
    execute_tool(tool, {}, query_opts, auth_allowed=False)
    assert upstream.records[-1]["query"] == []

    cookie_opts = local_options(auth=AuthConfig("cookie", "sid", "abc", "pre:"))
    execute_tool(tool, {}, cookie_opts, auth_allowed=True)
    assert upstream.records[-1]["headers"]["cookie"] == "sid=pre%3Aabc"
    execute_tool(tool, {}, cookie_opts, auth_allowed=False)
    assert "cookie" not in upstream.records[-1]["headers"]


def test_extra_headers_and_security_validation(upstream):
    tool = tool_for(upstream.base_url, "/echo")
    execute_tool(tool, {}, local_options(extra_headers={"X-Custom": "yes"}))
    assert upstream.records[-1]["headers"]["x-custom"] == "yes"
    for bad_headers in ({"Host": "evil"}, {"Content-Length": "1"}, {"X-Bad": "a\nb"}):
        with pytest.raises(UpstreamError):
            execute_tool(tool, {}, local_options(extra_headers=bad_headers))
    bad_header_param = tool_for(
        upstream.base_url,
        "/echo",
        parameters=[{"name": "X-Test", "in": "header", "schema": {"type": "string"}}],
    )
    with pytest.raises(UpstreamError):
        execute_tool(bad_header_param, {"X-Test": "ok\r\nEvil: 1"}, local_options())
    bad_cookie = tool_for(
        upstream.base_url,
        "/echo",
        parameters=[{"name": "bad name", "in": "cookie", "schema": {"type": "string"}}],
    )
    with pytest.raises(UpstreamError):
        execute_tool(bad_cookie, {"bad name": "v"}, local_options())


def test_json_body_and_response_parsing_with_widgets(upstream, example_spec_path):
    spec, _ = normalize_spec(load_spec(example_spec_path))
    catalog = build_catalog(spec, upstream.v1_url)
    create = catalog.get("create_widget")
    response = execute_tool(create, {"body": {"name": "Gamma", "color": "blue"}}, local_options())
    assert response.status == 201
    assert response.is_json is True
    assert response.json_value == {"id": "w-new", "name": "Gamma", "color": "blue"}
    record = upstream.records[-1]
    assert record["method"] == "POST"
    assert record["path"] == "/v1/widgets"
    assert record["headers"]["content-type"] == "application/json"
    assert record["body"] == b'{"name":"Gamma","color":"blue"}'

    listing = execute_tool(catalog.get("list_widgets"), {"limit": 5}, local_options())
    assert listing.status == 200
    assert len(listing.json_value["widgets"]) == 2
    assert upstream.records[-1]["query"] == [("limit", "5")]


def test_form_multipart_and_raw_bodies(upstream):
    form_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"application/x-www-form-urlencoded": {"schema": {"type": "object"}}}},
    )
    execute_tool(form_tool, {"body": {"a": "1", "b": ["x", "y"], "skip": None}}, local_options())
    record = upstream.records[-1]
    assert record["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert record["body"] == b"a=1&b=x&b=y"
    # A spec may declare the form body as one string (spoonacular): it is sent
    # as already-encoded form text.
    execute_tool(form_tool, {"body": "text=I like tacos&lang=en"}, local_options())
    assert upstream.records[-1]["body"] == b"text=I like tacos&lang=en"
    with pytest.raises(UpstreamError):
        execute_tool(form_tool, {"body": ["not", "object"]}, local_options())

    multipart_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"multipart/form-data": {"schema": {"type": "object"}}}},
    )
    execute_tool(multipart_tool, {"body": {"a": "hello", "b": ["x", "y"]}}, local_options())
    record = upstream.records[-1]
    content_type = record["headers"]["content-type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    text = record["body"].decode("utf-8")
    assert 'name="a"' in text and "hello" in text
    assert text.count('name="b"') == 2
    assert text.rstrip().endswith("--")
    # A non-object multipart body (Jira's file upload) names no part: it goes
    # out as the "file" part, one part per list item.
    execute_tool(multipart_tool, {"body": "file-bytes"}, local_options())
    text = upstream.records[-1]["body"].decode("utf-8")
    assert text.count('name="file"') == 1 and "file-bytes" in text
    execute_tool(multipart_tool, {"body": ["c1", "c2"]}, local_options())
    assert upstream.records[-1]["body"].decode("utf-8").count('name="file"') == 2

    raw_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"text/plain": {"schema": {"type": "string"}}}},
    )
    execute_tool(raw_tool, {"body": "raw text"}, local_options())
    record = upstream.records[-1]
    assert record["headers"]["content-type"] == "text/plain"
    assert record["body"] == b"raw text"
    execute_tool(raw_tool, {"body": {"k": 1}}, local_options())
    assert upstream.records[-1]["body"] == b'{"k":1}'

    json_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"application/json": {"schema": {"type": "object"}}}},
    )
    with pytest.raises(UpstreamError):
        execute_tool(json_tool, {"body": {"bad": b"bytes"}}, local_options())


def test_response_variants_text_binary_truncated_empty_and_errors(upstream):
    text = execute_tool(tool_for(upstream.base_url, "/text"), {}, local_options())
    assert text.status == 200
    assert text.is_text is True and text.is_json is False
    assert text.text == "hello text"

    binary = execute_tool(tool_for(upstream.base_url, "/binary"), {}, local_options())
    assert binary.is_text is False
    assert binary.body == b"\x00\x01\x02\xff"

    huge = execute_tool(tool_for(upstream.base_url, "/huge"), {}, local_options(max_response_bytes=100))
    assert huge.truncated is True
    assert len(huge.body) == 100
    assert huge.is_json is False

    empty = execute_tool(tool_for(upstream.base_url, "/empty"), {}, local_options())
    assert empty.status == 204
    assert empty.body == b""

    bad_json = execute_tool(tool_for(upstream.base_url, "/badjson"), {}, local_options())
    assert bad_json.status == 200
    assert bad_json.is_json is False
    assert "invalid JSON" in (bad_json.json_error or "")

    missing = execute_tool(tool_for(upstream.base_url, "/error"), {}, local_options())
    assert missing.status == 404
    assert missing.is_json is True
    assert missing.json_value == {"error": "missing"}
    assert "Not Found" in missing.reason

    failure = execute_tool(tool_for(upstream.base_url, "/error-text"), {}, local_options())
    assert failure.status == 500
    assert failure.text == "boom"
    assert failure.is_text is True


def test_timeout_and_dns_enforcement(upstream):
    tool = tool_for(upstream.base_url, "/slow")
    with pytest.raises(UpstreamError, match="timed out"):
        execute_tool(tool, {}, local_options(timeout=0.15))
    with pytest.raises(UpstreamError, match="non-public"):
        execute_tool(tool, {}, local_options(allow_private_hosts=False))


def test_redirects_disabled_and_followed(upstream):
    redirect_tool = tool_for(upstream.base_url, "/redirect")
    with pytest.raises(UpstreamError, match="redirects are disabled"):
        execute_tool(redirect_tool, {}, local_options())
    response = execute_tool(redirect_tool, {}, local_options(allow_redirects=True))
    assert response.status == 200
    assert response.json_value["path"] == "/echo"
    assert response.json_value["query"] == [["redirected", "1"]]
    assert [record["path"] for record in upstream.records] == ["/redirect", "/redirect", "/echo"]


def test_redirect_303_and_307_semantics(upstream):
    tool303 = tool_for(
        upstream.base_url,
        "/redirect303",
        method="post",
        request_body={"content": {"application/json": {"schema": {"type": "object"}}}},
    )
    response = execute_tool(tool303, {"body": {"x": 1}}, local_options(allow_redirects=True))
    assert response.json_value["method"] == "GET"
    first, second = upstream.records[-2:]
    assert first["method"] == "POST" and first["body"] == b'{"x":1}'
    assert second["method"] == "GET" and second["body"] == b""
    assert "content-type" not in second["headers"]

    tool307 = tool_for(
        upstream.base_url,
        "/redirect307",
        method="post",
        request_body={"content": {"application/json": {"schema": {"type": "object"}}}},
    )
    response = execute_tool(tool307, {"body": {"x": 1}}, local_options(allow_redirects=True))
    assert response.json_value["method"] == "POST"
    first, second = upstream.records[-2:]
    assert first["method"] == "POST"
    assert second["method"] == "POST"
    assert second["body"] == b'{"x":1}'
    assert second["headers"]["content-type"] == "application/json"


def test_redirect_limits_missing_location_and_invalid_target(upstream):
    loop = tool_for(upstream.base_url, "/redirect-loop")
    with pytest.raises(UpstreamError, match="maximum of 2 redirects"):
        execute_tool(loop, {}, local_options(allow_redirects=True, max_redirects=2))
    no_location = tool_for(upstream.base_url, "/redirect-nolocation")
    with pytest.raises(UpstreamError, match="without a Location"):
        execute_tool(no_location, {}, local_options(allow_redirects=True))
    bad_target = tool_for(upstream.base_url, "/redirect-cross")
    upstream.server.cross_url = "file:///etc/passwd"
    with pytest.raises(UpstreamError):
        execute_tool(bad_target, {}, local_options(allow_redirects=True))


def test_redirect_same_origin_keeps_auth_cross_origin_strips_credentials(upstream, upstream2):
    auth = AuthConfig("header", "Authorization", "Bearer topsecret", "")
    tool = tool_for(upstream.base_url, "/redirect")
    execute_tool(tool, {}, local_options(allow_redirects=True, auth=auth))
    final_record = upstream.records[-1]
    assert final_record["path"] == "/echo"
    assert final_record["headers"]["authorization"] == "Bearer topsecret"

    upstream.server.cross_url = upstream2.base_url + "/echo?cross=1"
    cross = tool_for(upstream.base_url, "/redirect-cross")
    options = local_options(
        allow_redirects=True,
        auth=auth,
        extra_headers={"Cookie": "sid=1", "X-Keep": "yes"},
    )
    response = execute_tool(cross, {}, options)
    assert response.status == 200
    second = upstream2.records[-1]
    assert second["path"] == "/echo"
    assert second["query"] == [("cross", "1")]
    assert "authorization" not in second["headers"]
    assert "cookie" not in second["headers"]
    assert second["headers"]["x-keep"] == "yes"


def test_url_policy_host_patterns_and_dns_failures(monkeypatch):
    options = CallerOptions(allow_hosts=("", "API.EXAMPLE.COM."))
    assert validate_upstream_url(
        "https://api.example.com./v1", options, resolve_dns=False
    ) == "https://api.example.com./v1"
    with pytest.raises(UpstreamError, match="invalid upstream URL"):
        validate_upstream_url("https://[::1", CallerOptions(), resolve_dns=False)

    def fake_resolver(exc=None, result=None):
        def resolve(*args, **kwargs):
            if exc is not None:
                raise exc
            return result
        return resolve

    dns_options = CallerOptions()
    monkeypatch.setattr(upstream_module.socket, "getaddrinfo", fake_resolver(exc=socket.gaierror("no dns")))
    with pytest.raises(UpstreamError, match="could not resolve upstream host"):
        validate_upstream_url("https://api.example.com/x", dns_options)
    monkeypatch.setattr(upstream_module.socket, "getaddrinfo", fake_resolver(exc=OSError("dns down")))
    with pytest.raises(UpstreamError, match="could not resolve upstream host"):
        validate_upstream_url("https://api.example.com/x", dns_options)
    monkeypatch.setattr(upstream_module.socket, "getaddrinfo", fake_resolver(result=[]))
    with pytest.raises(UpstreamError, match="did not resolve to any address"):
        validate_upstream_url("https://api.example.com/x", dns_options)
    monkeypatch.setattr(
        upstream_module.socket,
        "getaddrinfo",
        fake_resolver(
            result=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
            ]
        ),
    )
    assert validate_upstream_url("https://api.example.com/x", dns_options)


def test_scalar_helpers_and_invalid_header_name(upstream):
    assert _scalar(None) == ""
    assert _scalar(True) == "true"
    assert _scalar(False) == "false"
    assert _scalar({"a": [1, "x"]}) == '{"a":[1,"x"]}'
    assert _scalar(3.5) == "3.5"
    tool = tool_for(upstream.base_url, "/echo")
    with pytest.raises(UpstreamError, match="invalid HTTP header name"):
        execute_tool(tool, {}, local_options(extra_headers={"Bad Header": "value"}))


@pytest.mark.parametrize(
    ("style", "explode", "value", "suffix"),
    [
        ("label", True, ["a", "b"], ".a.b"),
        ("matrix", True, ["a", "b"], ";id=a;id=b"),
        ("matrix", False, [], ""),
        ("label", True, {"a": "1", "b": "2"}, ".a=1.b=2"),
        ("label", False, {"a": "1", "b": "2"}, ".a,1,b,2"),
        ("matrix", True, {"a": "1", "b": "2"}, ";a=1;b=2"),
        ("simple", True, {"a": "1", "b": "2"}, "a=1,b=2"),
        ("simple", False, {"a": "1", "b": "2"}, "a,1,b,2"),
        ("label", True, "x", ".x"),
        ("matrix", True, "x", ";id=x"),
    ],
)
def test_path_parameter_container_styles(upstream, style, explode, value, suffix):
    tool = tool_for(
        upstream.base_url,
        "/echo/{id}",
        parameters=[
            {
                "name": "id",
                "in": "path",
                "required": True,
                "style": style,
                "explode": explode,
                "schema": {"type": "object" if isinstance(value, dict) else "string"},
            }
        ],
    )
    url = build_request_url(tool, {"id": value}, local_options(), True)
    assert urllib.parse.urlsplit(url).path == "/echo/" + suffix


def test_query_object_and_delimited_serialization(upstream):
    parameters = [
        {"name": "who", "in": "query", "style": "form", "explode": True, "schema": {"type": "object"}},
        {"name": "deep_list", "in": "query", "style": "deepObject", "schema": {"type": "object"}},
        {"name": "deep_obj", "in": "query", "style": "deepObject", "schema": {"type": "object"}},
        {"name": "space_d", "in": "query", "style": "spaceDelimited", "explode": False, "schema": {"type": "object"}},
        {"name": "pipe_d", "in": "query", "style": "pipeDelimited", "explode": False, "schema": {"type": "object"}},
        {"name": "flat", "in": "query", "style": "simple", "explode": False, "schema": {"type": "object"}},
        {"name": "form_flat", "in": "query", "style": "form", "explode": False, "schema": {"type": "object"}},
    ]
    tool = tool_for(upstream.base_url, "/echo", parameters=parameters)
    arguments = {
        "who": {"first name": "v"},
        "deep_list": {"a": ["1", "2"]},
        "deep_obj": {"n": {"k": 1}},
        "space_d": {"a": "1", "b": "2"},
        "pipe_d": {"a": "1", "b": "2"},
        "flat": {"a": "1", "b": "2"},
        "form_flat": {"a": "1", "b": "2"},
    }
    _, query = parse_query(build_request_url(tool, arguments, local_options(), True))
    assert query == [
        ("first name", "v"),
        ("deep_list[a]", "1"),
        ("deep_list[a]", "2"),
        ("deep_obj[n]", '{"k":1}'),
        ("space_d", "a 1 b 2"),
        ("pipe_d", "a|1|b|2"),
        ("flat", "a,1,b,2"),
        ("form_flat", "a,1,b,2"),
    ]


def test_header_cookie_serialization_and_auth_precedence(upstream):
    parameters = [
        {"name": "X-List", "in": "header", "schema": {"type": "array"}},
        {"name": "X-Exp", "in": "header", "style": "simple", "explode": True, "schema": {"type": "object"}},
        {"name": "X-Flat", "in": "header", "style": "simple", "explode": False, "schema": {"type": "object"}},
        {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
        {"name": "session", "in": "cookie", "schema": {"type": "string"}},
        {"name": "prefs", "in": "cookie", "schema": {"type": "object"}},
    ]
    tool = tool_for(upstream.base_url, "/echo", parameters=parameters)
    auth = AuthConfig("header", "Authorization", "Bearer new", "")
    options = local_options(
        auth=auth,
        extra_headers={"x-trace": "old", "authorization": "old", "Cookie": "base=1"},
    )
    execute_tool(
        tool,
        {
            "X-List": ["a", "b"],
            "X-Exp": {"a": "1", "b": "2"},
            "X-Flat": {"a": "1", "b": "2"},
            "X-Trace": "new",
            "session": "s",
            "prefs": {"a": 1},
        },
        options,
    )
    headers = upstream.records[-1]["headers"]
    assert headers["x-list"] == "a,b"
    assert headers["x-exp"] == "a=1,b=2"
    assert headers["x-flat"] == "a,1,b,2"
    assert headers["x-trace"] == "new"
    assert headers["authorization"] == "Bearer new"
    assert headers["cookie"] == "base=1; session=s; prefs=a%3D1"


def test_build_request_url_rejects_bad_base_and_handles_relative_path(upstream):
    missing = tool_for(upstream.base_url, "/echo")
    missing.path = "/echo/{missing}"
    with pytest.raises(UpstreamError, match="has no parameter binding"):
        build_request_url(missing, {}, local_options(), True)

    bad_base = tool_for(upstream.base_url, "/echo")
    bad_base.base_url = "ftp://api.example.com/v1"
    with pytest.raises(UpstreamError, match="absolute http"):
        build_request_url(bad_base, {}, local_options(), True)

    relative = tool_for(upstream.base_url, "/echo")
    relative.path = "echo"
    url = build_request_url(relative, {}, local_options(), True)
    assert urllib.parse.urlsplit(url).path == "/echo"


def test_form_multipart_and_raw_edge_encodings(upstream):
    form_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"application/x-www-form-urlencoded": {"schema": {"type": "object"}}}},
    )
    execute_tool(form_tool, {"body": None}, local_options())
    assert upstream.records[-1]["body"] == b""
    execute_tool(form_tool, {"body": {"a": {"b": 1}, "list": [{"x": 1}, "s"]}}, local_options())
    assert urllib.parse.parse_qs(upstream.records[-1]["body"].decode("utf-8")) == {
        "a": ['{"b":1}'],
        "list": ['{"x":1}', "s"],
    }

    multipart_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"multipart/form-data": {"schema": {"type": "object"}}}},
    )
    execute_tool(
        multipart_tool,
        {"body": {"skip": None, "meta": {"a": 1}, "tags": ["x", {"y": 2}]}},
        local_options(),
    )
    multipart = upstream.records[-1]["body"]
    assert b'name="skip"' not in multipart
    assert b'{"a":1}' in multipart
    assert b'{"y":2}' in multipart

    raw_tool = tool_for(
        upstream.base_url,
        "/echo",
        method="post",
        request_body={"content": {"application/octet-stream": {"schema": {"type": "string"}}}},
    )
    execute_tool(raw_tool, {"body": None}, local_options())
    assert upstream.records[-1]["body"] == b""
    execute_tool(raw_tool, {"body": b"raw-bytes"}, local_options())
    assert upstream.records[-1]["body"] == b"raw-bytes"

    raw_tool.body_kind = "unsupported-kind"
    with pytest.raises(UpstreamError, match="unsupported request body kind"):
        execute_tool(raw_tool, {"body": "x"}, local_options())


def test_response_helpers_and_error_redaction():
    assert _is_text_content_type("application/octet-stream", b"\x00\x01") is False
    assert _decode_text(b"hello", "text/plain; charset=not-a-real-charset") == "hello"
    sniffed = _build_response(
        200,
        "OK",
        {"Content-Type": "text/plain; charset=utf-8"},
        b'{"a":1}',
        False,
        "https://api.example.com/x",
    )
    assert sniffed.is_json is True
    assert sniffed.json_value == {"a": 1}
    bad_json = _build_response(
        200,
        "OK",
        {"Content-Type": "application/problem+json"},
        b"{bad",
        False,
        "https://api.example.com/x",
    )
    assert bad_json.is_json is False
    assert "upstream returned invalid JSON" in (bad_json.json_error or "")
    options = local_options(auth=AuthConfig("header", "Authorization", "s3cret", ""))
    assert _redact("failed at https://api.example.com/x?key=s3cret for s3cret", options) == "failed at <url> for ***"


def test_transport_error_mapping_and_redirect_header_validation(upstream, monkeypatch):
    with pytest.raises(UpstreamError, match="redirect Location header is invalid"):
        _sanitize_redirect_location("http://example.com/x\r\nX-Evil: 1")

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    with pytest.raises(UpstreamError, match="upstream request failed"):
        execute_tool(
            tool_for(f"http://127.0.0.1:{port}", "/echo"),
            {},
            local_options(timeout=1.0),
        )

    class FailingOpener:
        def __init__(self, exc):
            self.exc = exc

        def open(self, request, timeout):
            raise self.exc

    tool = tool_for(upstream.base_url, "/echo")
    for exc, message in (
        (ssl.SSLError("bad handshake"), "TLS handshake failed"),
        (OSError("connection reset"), "upstream request failed"),
    ):
        monkeypatch.setattr(
            upstream_module.urllib.request,
            "build_opener",
            lambda *args, _exc=exc, **kwargs: FailingOpener(_exc),
        )
        with pytest.raises(UpstreamError, match=message):
            execute_tool(tool, {}, local_options())


def test_path_fragment_and_literal_query_in_path_template(upstream):
    # Generated specs (AWS, Box) make path keys unique with a fragment that is
    # never sent; the declared query parameters must still go out.
    aws_tool = tool_for(
        upstream.base_url,
        "/#Action=DescribeThing",
        parameters=[
            {"name": "Action", "in": "query", "required": True, "schema": {"type": "string", "enum": ["DescribeThing"]}},
            {"name": "Limit", "in": "query", "schema": {"type": "integer"}},
        ],
    )
    url = build_request_url(aws_tool, {"Action": "DescribeThing", "Limit": 3}, local_options(), True)
    parsed, query = parse_query(url)
    assert "#" not in url and parsed.path == "/"
    assert query == [("Action", "DescribeThing"), ("Limit", "3")]

    s3_tool = tool_for(
        upstream.base_url,
        "/{Bucket}#cors",
        parameters=[{"name": "Bucket", "in": "path", "required": True, "schema": {"type": "string"}}],
    )
    url = build_request_url(s3_tool, {"Bucket": "b1"}, local_options(), True)
    assert urllib.parse.urlsplit(url).path == "/b1"

    # A literal query in the path (Flickr, Weatherbit) is kept and joined with
    # the declared query parameters by "&", placeholders filled.
    weather_tool = tool_for(
        upstream.base_url,
        "/alerts?lat={lat}&lon={lon}",
        parameters=[
            {"name": "lat", "in": "path", "required": True, "schema": {"type": "number"}},
            {"name": "lon", "in": "path", "required": True, "schema": {"type": "number"}},
            {"name": "key", "in": "query", "schema": {"type": "string"}},
        ],
    )
    url = build_request_url(weather_tool, {"lat": 1.5, "lon": 2, "key": "k"}, local_options(), True)
    parsed, query = parse_query(url)
    assert parsed.path == "/alerts"
    assert query == [("lat", "1.5"), ("lon", "2"), ("key", "k")]

    flag_tool = tool_for(upstream.base_url, "/rest?method=flickr.test&flag")
    url = build_request_url(flag_tool, {}, local_options(), True)
    assert url.endswith("/rest?method=flickr.test&flag")
    execute_tool(flag_tool, {}, local_options())
    assert upstream.records[-1]["path"] == "/rest"


def test_compressed_response_bodies_are_decoded_within_the_limit():
    import gzip
    import io
    import zlib

    from mcpforge.upstream import _read_limited

    class Stream(io.BytesIO):
        def __init__(self, data, encoding):
            super().__init__(data)
            self.headers = {"Content-Encoding": encoding}

    body = b'{"ok": true, "pad": "' + b"x" * 1000 + b'"}'
    assert _read_limited(Stream(gzip.compress(body), "gzip"), 10_000) == (body, False)
    assert _read_limited(Stream(zlib.compress(body), "deflate"), 10_000) == (body, False)
    raw_deflate = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    raw = raw_deflate.compress(body) + raw_deflate.flush()
    assert _read_limited(Stream(raw, "deflate"), 10_000) == (body, False)
    assert _read_limited(Stream(body, "identity"), 10_000) == (body, False)
    # A small compressed body that expands past the limit is cut, not expanded.
    bomb = gzip.compress(b"0" * 5_000_000)
    data, truncated = _read_limited(Stream(bomb, "gzip"), 1000)
    assert truncated is True and len(data) == 1000
    with pytest.raises(UpstreamError, match="cannot decode"):
        _read_limited(Stream(b"\x00\x01", "br"), 1000)
    with pytest.raises(UpstreamError, match="corrupt gzip"):
        _read_limited(Stream(b"not gzip at all", "gzip"), 1000)


def test_safe_requests_retry_once_on_a_dropped_connection(upstream, monkeypatch):
    import http.client
    import socket

    from mcpforge import upstream as upstream_module
    from mcpforge.upstream import TransientUpstreamError, _is_transient

    assert _is_transient(http.client.RemoteDisconnected("closed"))
    assert _is_transient(ConnectionResetError(104, "reset"))
    assert _is_transient(socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"))
    assert not _is_transient(socket.gaierror(socket.EAI_NONAME, "Name or service not known"))
    assert not _is_transient(TimeoutError("timed out"))

    monkeypatch.setattr(upstream_module.time, "sleep", lambda seconds: None)
    real_once = upstream_module._execute_once
    calls = []

    def flaky_once(binding, arguments, options, auth_allowed):
        calls.append(binding.method)
        if len(calls) == 1:
            raise TransientUpstreamError("upstream request failed: Remote end closed connection")
        return real_once(binding, arguments, options, auth_allowed)

    monkeypatch.setattr(upstream_module, "_execute_once", flaky_once)
    get_tool = tool_for(upstream.base_url, "/echo")
    assert execute_tool(get_tool, {}, local_options()).status == 200
    assert calls == ["GET", "GET"]

    calls.clear()
    post_tool = tool_for(upstream.base_url, "/echo", method="post")
    with pytest.raises(TransientUpstreamError):
        execute_tool(post_tool, {}, local_options())
    assert calls == ["POST"]

    calls.clear()

    def always_down(binding, arguments, options, auth_allowed):
        calls.append(binding.method)
        raise TransientUpstreamError("upstream request failed: reset")

    monkeypatch.setattr(upstream_module, "_execute_once", always_down)
    with pytest.raises(UpstreamError):
        execute_tool(get_tool, {}, local_options())
    assert calls == ["GET", "GET"]


def test_slow_drip_response_body_is_cut_off_by_the_timeout(monkeypatch):
    # A server that sends a few bytes every few seconds never trips the
    # per-read socket timeout; the whole body must still arrive in time.
    from mcpforge import upstream as upstream_module
    from mcpforge.upstream import _read_limited

    clock = {"now": 0.0}
    monkeypatch.setattr(upstream_module.time, "monotonic", lambda: clock["now"])

    class Drip:
        headers: dict = {}

        def read1(self, size):
            clock["now"] += 4.0
            return b"x"

    with pytest.raises(UpstreamError, match="did not arrive within 30s"):
        _read_limited(Drip(), 10_000, 30)

    class Quick:
        headers: dict = {}

        def __init__(self):
            self.parts = [b"ab", b"cd", b""]

        def read1(self, size):
            return self.parts.pop(0)

    assert _read_limited(Quick(), 10_000, 30) == (b"abcd", False)
    assert _read_limited(Quick(), 3, 30) == (b"abc", True)


def test_accepts_gzip_for_apis_that_require_it(upstream):
    # rata.digitraffic.fi answers 406 to a client that does not accept gzip.
    tool = tool_for(upstream.base_url, "/gzip-only")
    result = execute_tool(tool, {}, local_options())
    assert result.status == 200
    assert upstream.records[-1]["headers"]["accept-encoding"] == "gzip, deflate"
    assert '"compressed": true' in result.text


def test_an_answer_that_is_cut_off_is_not_passed_on():
    import http.client
    import io

    from mcpforge.upstream import _is_transient, _read_limited

    class Cut(io.BytesIO):
        length = 7  # bytes http.client still expected when the connection ended

    with pytest.raises(http.client.IncompleteRead) as caught:
        _read_limited(Cut(b"half an ans"), 1000)
    assert _is_transient(caught.value)
    assert _read_limited(Cut(b"x" * 50), 10) == (b"x" * 10, True)
