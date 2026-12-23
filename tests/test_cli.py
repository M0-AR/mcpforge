from __future__ import annotations

import argparse
import json
import os
import socket
import stat

import pytest

import mcpforge.cli as cli
from mcpforge.audit import AuditLog
from mcpforge.cli import CliError
from mcpforge.errors import SpecError


def parse(*argv: str):
    return cli.build_parser().parse_args(list(argv))


def auth_args(*flags: str):
    return parse("serve", "examples/widgets.json", *flags)


def write_spec(tmp_path, name: str, spec: dict) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(spec), encoding="utf-8")
    return str(path)


def minimal_spec(*, servers=None):
    return {
        "openapi": "3.0.3",
        "info": {"title": "Minimal API", "version": "1.0.0"},
        "servers": servers if servers is not None else [{"url": "https://api.example.com"}],
        "paths": {
            "/things": {
                "get": {
                    "operationId": "listThings",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }


def closed_port_url() -> str:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/mcp"


def test_parse_header_args():
    assert cli._parse_header_args(None) == {}
    assert cli._parse_header_args([]) == {}
    assert cli._parse_header_args([" X-One :  2 ", "X-Empty:"]) == {
        "X-One": "2",
        "X-Empty": "",
    }
    assert cli._parse_header_args(["X-One: 1", "x-one: 2"]) == {"x-one": "2"}
    assert cli._parse_header_args(["Authorization: Basic abc"]) == {
        "Authorization": "Basic abc"
    }

    bad_inputs = {
        "X-Test": "expected 'Name: value'",
        ": x": "invalid --header name",
        "Bad Name: x": "invalid --header name",
        "X-Test: a\nb": "newline or NUL",
        "X-Test: a\x00b": "newline or NUL",
        "Host: evil.example.com": "managed by the HTTP client",
        "connection: keep-alive": "managed by the HTTP client",
        "Content-Length: 5": "managed by the HTTP client",
        "Transfer-Encoding: chunked": "managed by the HTTP client",
    }
    for item, expected in bad_inputs.items():
        with pytest.raises(CliError) as excinfo:
            cli._parse_header_args([item])
        assert expected in str(excinfo.value)


def test_parse_methods():
    assert cli._parse_methods(None) is None
    assert cli._parse_methods("GET, post") == ["get", "post"]
    assert cli._parse_methods(" get , , DELETE ") == ["get", "delete"]
    for value in ("", " , "):
        with pytest.raises(CliError) as excinfo:
            cli._parse_methods(value)
        assert "at least one HTTP method" in str(excinfo.value)


def test_parse_bind():
    assert cli._parse_bind("8765") == ("127.0.0.1", 8765)
    assert cli._parse_bind("127.0.0.1:8080") == ("127.0.0.1", 8080)
    assert cli._parse_bind(":9000") == ("127.0.0.1", 9000)
    assert cli._parse_bind("localhost:0") == ("localhost", 0)
    assert cli._parse_bind("[::1]:8443") == ("::1", 8443)
    assert cli._parse_bind("::1:8443") == ("::1", 8443)
    assert cli._parse_bind("0.0.0.0:9999") == ("0.0.0.0", 9999)

    bad_values = (
        "",
        "   ",
        "abc",
        "host:",
        "host:abc",
        "host:70000",
        "host:-1",
        "bad host:80",
        "a/b:80",
        "[::1:80",
    )
    for value in bad_values:
        with pytest.raises(CliError):
            cli._parse_bind(value)


def test_is_loopback_host():
    for value in (
        "localhost",
        "LOCALHOST",
        "foo.localhost",
        "127.0.0.1",
        "127.1.2.3",
        "::1",
        "[::1]",
    ):
        assert cli._is_loopback_host(value) is True
    for value in ("0.0.0.0", "192.168.1.5", "example.com", "localhost.evil.com", ""):
        assert cli._is_loopback_host(value) is False


def test_normalize_origins():
    assert cli._normalize_origins(None) == ()
    assert cli._normalize_origins([]) == ()
    assert cli._normalize_origins(
        [
            "https://app.example.com",
            "https://app.example.com/",
            " http://localhost:3000 ",
        ]
    ) == ("https://app.example.com", "http://localhost:3000")

    bad_values = (
        "*",
        "ftp://example.com",
        "https://",
        "https://app.example.com/foo",
        "https://app.example.com?x=1",
        "https://app.example.com#fragment",
        "https://user:pass@app.example.com",
        "not a url",
    )
    for value in bad_values:
        with pytest.raises(CliError):
            cli._normalize_origins([value])


def test_canonical_auth_settings():
    assert cli._canonical_auth_settings(auth_args()) == ("header", "Authorization", None)
    assert cli._canonical_auth_settings(auth_args("--auth-in", "query")) == (
        "query",
        "api_key",
        None,
    )
    assert cli._canonical_auth_settings(auth_args("--auth-in", "cookie")) == (
        "cookie",
        "sessionid",
        None,
    )
    assert cli._canonical_auth_settings(
        auth_args("--auth-in", "header", "--auth-name", "X-Key", "--auth-prefix", "Token ")
    ) == ("header", "X-Key", "Token ")
    assert cli._canonical_auth_settings(auth_args("--auth-header", "X-API-Key")) == (
        "header",
        "X-API-Key",
        None,
    )
    assert cli._canonical_auth_settings(
        auth_args("--auth-header", "X-API-Key", "--auth-name", "x-api-key")
    ) == ("header", "X-API-Key", None)
    assert cli._canonical_auth_settings(
        auth_args("--auth-in", "query", "--auth-name", "a b")
    ) == ("query", "a b", None)

    bad_flags = (
        ("--auth-header", "X-A", "--auth-name", "X-B"),
        ("--auth-header", "X-A", "--auth-in", "query"),
        ("--auth-name", "Bad Name"),
        ("--auth-name", ""),
        ("--auth-name", "X\nY"),
        ("--auth-in", "cookie", "--auth-name", "bad name"),
    )
    for flags in bad_flags:
        with pytest.raises(CliError):
            cli._canonical_auth_settings(auth_args(*flags))


def test_resolve_auth(monkeypatch):
    monkeypatch.delenv("MCPFORGE_TEST_TOKEN", raising=False)
    assert cli._resolve_auth(auth_args()) is None

    for flags in (
        ("--auth-name", "X-Key"),
        ("--auth-prefix", "Token "),
        ("--auth-header", "X-Key"),
        ("--auth-in", "query"),
    ):
        with pytest.raises(CliError) as excinfo:
            cli._resolve_auth(auth_args(*flags))
        assert "require --auth-env" in str(excinfo.value)

    with pytest.raises(CliError) as excinfo:
        cli._resolve_auth(auth_args("--auth-env", "MCPFORGE_TEST_TOKEN"))
    assert "not set or empty" in str(excinfo.value)

    monkeypatch.setenv("MCPFORGE_TEST_TOKEN", "")
    with pytest.raises(CliError) as excinfo:
        cli._resolve_auth(auth_args("--auth-env", "MCPFORGE_TEST_TOKEN"))
    assert "not set or empty" in str(excinfo.value)

    monkeypatch.setenv("MCPFORGE_TEST_TOKEN", "secret")
    config = cli._resolve_auth(auth_args("--auth-env", "MCPFORGE_TEST_TOKEN"))
    assert (config.location, config.name, config.value, config.prefix) == (
        "header",
        "Authorization",
        "secret",
        "Bearer ",
    )

    config = cli._resolve_auth(
        auth_args("--auth-env", "MCPFORGE_TEST_TOKEN", "--auth-header", "X-API-Key")
    )
    assert (config.location, config.name, config.prefix) == ("header", "X-API-Key", "")

    config = cli._resolve_auth(
        auth_args("--auth-env", "MCPFORGE_TEST_TOKEN", "--auth-name", "Authorization", "--auth-prefix", "")
    )
    assert config.prefix == ""

    config = cli._resolve_auth(
        auth_args("--auth-env", "MCPFORGE_TEST_TOKEN", "--auth-in", "query")
    )
    assert (config.location, config.name, config.prefix) == ("query", "api_key", "")

    config = cli._resolve_auth(
        auth_args("--auth-env", "MCPFORGE_TEST_TOKEN", "--auth-in", "cookie")
    )
    assert (config.location, config.name, config.prefix) == ("cookie", "sessionid", "")

    monkeypatch.setenv("MCPFORGE_TEST_TOKEN", "line\nbreak")
    with pytest.raises(CliError) as excinfo:
        cli._resolve_auth(auth_args("--auth-env", "MCPFORGE_TEST_TOKEN"))
    assert "newline or NUL" in str(excinfo.value)

    monkeypatch.setenv("MCPFORGE_TEST_TOKEN", "secret")
    with pytest.raises(CliError) as excinfo:
        cli._resolve_auth(
            auth_args(
                "--auth-env",
                "MCPFORGE_TEST_TOKEN",
                "--auth-prefix",
                "X\nY",
            )
        )
    assert "--auth-prefix contains" in str(excinfo.value)


def test_resolve_hmac_key_and_audit(monkeypatch, tmp_path):
    monkeypatch.delenv("MCPFORGE_HMAC", raising=False)
    assert cli._resolve_hmac_key(None) is None
    with pytest.raises(CliError) as excinfo:
        cli._resolve_hmac_key("MCPFORGE_HMAC")
    assert "not set or empty" in str(excinfo.value)

    monkeypatch.setenv("MCPFORGE_HMAC", "")
    with pytest.raises(CliError):
        cli._resolve_hmac_key("MCPFORGE_HMAC")

    monkeypatch.setenv("MCPFORGE_HMAC", "key")
    assert cli._resolve_hmac_key("MCPFORGE_HMAC") == b"key"

    with pytest.raises(CliError) as excinfo:
        cli._resolve_audit(
            parse("serve", "spec.json", "--audit-hmac-env", "MCPFORGE_HMAC")
        )
    assert "requires --audit-log" in str(excinfo.value)

    disabled = cli._resolve_audit(parse("serve", "spec.json"))
    assert disabled.enabled is False

    log_path = tmp_path / "audit.jsonl"
    enabled = cli._resolve_audit(
        parse(
            "serve",
            "spec.json",
            "--audit-log",
            str(log_path),
            "--audit-hmac-env",
            "MCPFORGE_HMAC",
        )
    )
    assert enabled.enabled is True
    assert enabled.path == str(log_path)


def test_build_runtime_example(example_spec_path):
    catalog, core, warnings = cli._build_runtime(parse("serve", example_spec_path))
    assert catalog.name == "widgets-api"
    assert catalog.title == "Widgets API"
    assert len(catalog.tools) == 5
    assert catalog.base_url == "https://api.example.com/v1"
    assert warnings == []
    assert core.catalog is catalog
    assert core.list_ttl_ms == 300000


def test_build_runtime_overrides_and_warnings(example_spec_path, capsys):
    args = parse(
        "serve",
        example_spec_path,
        "--base-url",
        "https://api.other.test/v2",
        "--name",
        "custom",
        "--instructions",
        "hello",
        "--methods",
        "get",
        "--include",
        "widget",
        "--max-tools",
        "1",
        "--list-ttl-ms",
        "5",
        "--upstream-timeout",
        "2.5",
        "--max-response-bytes",
        "1024",
    )
    catalog, core, warnings = cli._build_runtime(args)
    assert catalog.name == "custom"
    assert catalog.instructions == "hello"
    assert catalog.base_url == "https://api.other.test/v2"
    assert len(catalog.tools) == 1
    assert all(tool.method == "GET" for tool in catalog.tools)
    assert core.list_ttl_ms == 5
    assert warnings == ["Spec matched 2 operations; truncated to --max-tools 1."]
    assert "mcpforge: warning:" in capsys.readouterr().err

    http_args = parse(
        "serve",
        example_spec_path,
        "--base-url",
        "http://127.0.0.1:9/v1",
        "--allow-http",
    )
    http_catalog, _, _ = cli._build_runtime(http_args)
    assert http_catalog.base_url == "http://127.0.0.1:9/v1"


def test_build_runtime_errors(example_spec_path, tmp_path):
    with pytest.raises(CliError) as excinfo:
        cli._build_runtime(
            parse("serve", example_spec_path, "--base-url", "http://127.0.0.1:9/v1")
        )
    assert "invalid API base URL" in str(excinfo.value)

    with pytest.raises(CliError) as excinfo:
        cli._build_runtime(
            parse("serve", example_spec_path, "--allow-host", "other.example.com")
        )
    assert "invalid API base URL" in str(excinfo.value)

    with pytest.raises(CliError) as excinfo:
        cli._build_runtime(parse("serve", example_spec_path, "--header", "Host: evil"))
    assert "managed by the HTTP client" in str(excinfo.value)

    with pytest.raises(CliError) as excinfo:
        cli._build_runtime(
            parse("serve", example_spec_path, "--audit-hmac-env", "MCPFORGE_HMAC")
        )
    assert "requires --audit-log" in str(excinfo.value)

    no_servers = write_spec(tmp_path, "noservers.json", minimal_spec(servers=[]))
    with pytest.raises(CliError) as excinfo:
        cli._build_runtime(parse("serve", no_servers))
    assert "no API base URL" in str(excinfo.value)

    with pytest.raises(SpecError):
        cli._build_runtime(parse("serve", example_spec_path, "--methods", "bogus"))

    with pytest.raises(SpecError):
        cli._build_runtime(parse("serve", example_spec_path, "--include", "["))

    with pytest.raises(CliError):
        cli._build_runtime(
            parse("serve", example_spec_path, "--auth-name", "X-Key")
        )


def test_cmd_serve_dispatch(example_spec_path, monkeypatch, capsys):
    calls = []

    def fake_stdio(core):
        calls.append(("stdio", core))
        return 7

    def fake_http(core, config):
        calls.append(("http", core, config))
        return 3

    monkeypatch.setattr(cli, "serve_stdio", fake_stdio)
    monkeypatch.setattr(cli, "serve_http", fake_http)

    assert cli.main(["serve", example_spec_path]) == 7
    assert len(calls) == 1
    assert calls[0][0] == "stdio"
    assert calls[0][1].catalog.name == "widgets-api"

    calls.clear()
    assert cli.main(["serve", example_spec_path, "--http"]) == 3
    assert len(calls) == 1
    _, core, config = calls[0]
    assert core.catalog.name == "widgets-api"
    assert (config.host, config.port, config.mcp_path) == ("127.0.0.1", 8765, "/mcp")
    assert config.token is None
    assert config.allowed_origins == ()

    calls.clear()
    assert (
        cli.main(
            [
                "serve",
                example_spec_path,
                "--http",
                "127.0.0.1:0",
                "--mcp-path",
                "api/mcp/",
                "--allow-origin",
                "https://app.example.com/",
            ]
        )
        == 3
    )
    _, _, config = calls[0]
    assert (config.host, config.port, config.mcp_path) == ("127.0.0.1", 0, "/api/mcp")
    assert config.allowed_origins == ("https://app.example.com",)

    calls.clear()
    monkeypatch.setenv("MCPFORGE_HTTP_TOKEN", "tok")
    assert (
        cli.main(
            [
                "serve",
                example_spec_path,
                "--http",
                "127.0.0.1:0",
                "--http-token-env",
                "MCPFORGE_HTTP_TOKEN",
            ]
        )
        == 3
    )
    assert calls[0][2].token == "tok"

    calls.clear()
    assert (
        cli.main(
            [
                "serve",
                example_spec_path,
                "--http",
                "0.0.0.0:8000",
                "--allow-insecure-bind",
            ]
        )
        == 3
    )
    assert calls[0][2].host == "0.0.0.0"
    capsys.readouterr()


def test_cmd_serve_http_validation_errors(example_spec_path, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "serve_http", lambda core, config: called.append(config) or 0)
    monkeypatch.setattr(cli, "serve_stdio", lambda core: called.append(core) or 0)

    def expect_error(argv, fragment):
        called.clear()
        assert cli.main(["serve", example_spec_path, *argv]) == 2
        assert fragment in capsys.readouterr().err
        assert called == []

    expect_error(["--http-token-env", "MCPFORGE_HTTP_TOKEN"], "require --http")
    expect_error(["--allow-insecure-bind"], "require --http")
    expect_error(["--allow-origin", "https://app.example.com"], "require --http")
    expect_error(["--tls-cert", "cert.pem"], "require --http")
    expect_error(["--mcp-path", "/custom"], "--mcp-path requires --http")
    expect_error(["--http", "abc"], "invalid --http address")
    expect_error(["--http", "0.0.0.0:8000"], "refusing to bind HTTP")
    expect_error(["--http", "127.0.0.1:0", "--allow-origin", "*"], "not allowed")
    expect_error(
        ["--http", "127.0.0.1:0", "--tls-cert", "cert.pem"],
        "must be provided together",
    )
    expect_error(
        ["--http", "127.0.0.1:0", "--tls-cert", "missing.pem", "--tls-key", "missing.key"],
        "file not found",
    )
    expect_error(["--http", "127.0.0.1:0", "--mcp-path", "/mcp?x=1"], "invalid --mcp-path")
    expect_error(["--http", "127.0.0.1:0", "--mcp-path", "/../mcp"], "invalid --mcp-path")
    expect_error(
        ["--http", "127.0.0.1:0", "--http-token-env", "MCPFORGE_MISSING_TOKEN"],
        "not set or empty",
    )


def test_tools_resolves_relative_server_url_against_spec_url(monkeypatch, capsys):
    document = {
        "openapi": "3.0.3",
        "info": {"title": "Pets", "version": "1"},
        "servers": [{"url": "/api/v3"}],
        "paths": {"/pets": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    seen = []
    monkeypatch.setattr(cli, "load_spec", lambda source, max_bytes: seen.append(source) or document)
    assert cli.main(["tools", "https://pets.example.com/api/v3/openapi.json", "--json"]) == 0
    assert seen == ["https://pets.example.com/api/v3/openapi.json"]
    assert json.loads(capsys.readouterr().out)["base_url"] == "https://pets.example.com/api/v3"


def test_tools_command(example_spec_path, capsys):
    assert cli.main(["tools", example_spec_path]) == 0
    output = capsys.readouterr().out
    assert "Widgets API (1.0.0) - 5 tools" in output
    assert "Base URL: https://api.example.com/v1" in output
    assert "NAME" in output and "METHOD" in output and "DESCRIPTION" in output
    assert "list_widgets" in output and "delete_widget" in output
    assert "structured" in output and "text" in output

    assert cli.main(["tools", example_spec_path, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["name"] == "widgets-api"
    assert payload["title"] == "Widgets API"
    assert payload["version"] == "1.0.0"
    assert payload["base_url"] == "https://api.example.com/v1"
    assert payload["tool_count"] == 5
    assert len(payload["tools"]) == 5
    assert payload["warnings"] == []
    assert {tool["name"] for tool in payload["tools"]} >= {"list_widgets", "get_widget"}

    assert cli.main(["tools", example_spec_path, "--include", "zzz"]) == 0
    output = capsys.readouterr().out
    assert "0 tools" in output
    assert "No tools matched the selection." in output

    assert cli.main(["tools", example_spec_path, "--max-tools", "2"]) == 0
    captured = capsys.readouterr()
    assert "2 tools" in captured.out
    assert "Warning: Spec matched 5 operations" in captured.out
    assert "mcpforge: warning:" in captured.err


def test_max_spec_bytes_option(example_spec_path, capsys):
    size = os.path.getsize(example_spec_path)
    assert cli.main(["tools", example_spec_path, "--max-spec-bytes", str(size - 1)]) == 2
    assert f"spec exceeds {size - 1} bytes" in capsys.readouterr().err
    assert cli.main(["tools", example_spec_path, "--max-spec-bytes", str(size)]) == 0
    assert "5 tools" in capsys.readouterr().out


def test_doctor_command_static(example_spec_path, capsys):
    assert cli.main(["doctor", example_spec_path]) == 0
    output = capsys.readouterr().out
    assert "mcpforge doctor: Widgets API (5 tools)" in output
    assert "Static checks:" in output
    assert "PASS SPEC_LOADED" in output
    assert "INFO AUTH_NOT_CONFIGURED" in output
    assert "Summary: 4 passed, 0 warnings, 0 failed, 2 info, 0 skipped" in output

    assert cli.main(["doctor", example_spec_path, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["summary"] == {"pass": 4, "warn": 0, "fail": 0, "info": 2, "skip": 0}
    assert payload["live"] is None
    codes = {item["code"] for item in payload["static"]}
    assert {"SPEC_LOADED", "TOOLS_PRESENT", "BASE_URL_HTTPS"} <= codes


def test_doctor_command_live(example_spec_path, start_mcp_server, capsys):
    server = start_mcp_server()
    assert cli.main(["doctor", example_spec_path, "--url", server.url]) == 0
    output = capsys.readouterr().out
    assert f"Live checks ({server.url}):" in output
    assert "PASS LIVE_DISCOVER" in output
    assert "PASS LIVE_SUMMARY" in output

    assert cli.main(["doctor", example_spec_path, "--url", server.url, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["live"] is not None
    assert any(item["code"] == "LIVE_TOOLS_LIST" for item in payload["live"])

    assert cli.main(["doctor", example_spec_path, "--url", closed_port_url(), "--live-timeout", "0.5"]) == 1
    output = capsys.readouterr().out
    assert "FAIL LIVE_CONNECTION" in output
    assert "failed" in output

    token_server = start_mcp_server(token="tok")
    assert (
        cli.main(
            [
                "doctor",
                example_spec_path,
                "--url",
                token_server.url,
                "--expect-auth",
            ]
        )
        == 0
    )
    assert "PASS LIVE_AUTH_REQUIRED" in capsys.readouterr().out

    assert cli.main(["doctor", example_spec_path, "--expect-auth"]) == 2
    assert "--expect-auth requires --url" in capsys.readouterr().err
    assert cli.main(["doctor", example_spec_path, "--bearer-env", "MCPFORGE_BEARER"]) == 2
    assert "--bearer-env requires --url" in capsys.readouterr().err
    assert (
        cli.main(
            [
                "doctor",
                example_spec_path,
                "--url",
                token_server.url,
                "--bearer-env",
                "MCPFORGE_MISSING_BEARER",
            ]
        )
        == 2
    )
    assert "not set or empty" in capsys.readouterr().err


def test_emit_argv_round_trip(example_spec_path):
    args = parse("emit", example_spec_path, "-o", "out.py")
    argv = cli._emit_argv(args)
    assert argv == ["serve", os.path.abspath(example_spec_path)]

    args = parse(
        "emit",
        "https://example.com/openapi.json",
        "-o",
        "out.py",
        "--base-url",
        "https://api.example.com/v1",
        "--name",
        "custom",
        "--instructions",
        "hello",
        "--include",
        "widget",
        "--exclude",
        "delete",
        "--methods",
        "get,post",
        "--tag",
        "public",
        "--max-tools",
        "4",
        "--max-spec-bytes",
        "2048",
        "--allow-http",
        "--allow-private-hosts",
        "--allow-host",
        "api.example.com",
        "--allow-redirects",
        "--upstream-timeout",
        "2.5",
        "--max-response-bytes",
        "1024",
        "--header",
        "X-Test: 1",
        "--audit-log",
        "audit.jsonl",
        "--list-ttl-ms",
        "5",
    )
    argv = cli._emit_argv(args)
    assert argv[0] == "serve"
    assert argv[1] == "https://example.com/openapi.json"
    for flag, value in (
        ("--base-url", "https://api.example.com/v1"),
        ("--name", "custom"),
        ("--instructions", "hello"),
        ("--include", "widget"),
        ("--exclude", "delete"),
        ("--methods", "get,post"),
        ("--tag", "public"),
        ("--max-tools", "4"),
        ("--max-spec-bytes", "2048"),
        ("--allow-host", "api.example.com"),
        ("--upstream-timeout", "2.5"),
        ("--max-response-bytes", "1024"),
        ("--header", "X-Test: 1"),
        ("--audit-log", os.path.abspath("audit.jsonl")),
        ("--list-ttl-ms", "5"),
    ):
        index = argv.index(flag)
        assert argv[index + 1] == value
    for flag in ("--allow-http", "--allow-private-hosts", "--allow-redirects"):
        assert flag in argv

    auth = parse(
        "emit",
        example_spec_path,
        "-o",
        "out.py",
        "--auth-env",
        "MCPFORGE_TOKEN",
        "--auth-in",
        "query",
        "--auth-name",
        "api_key",
    )
    argv = cli._emit_argv(auth)
    assert argv[argv.index("--auth-env") + 1] == "MCPFORGE_TOKEN"
    assert argv[argv.index("--auth-in") + 1] == "query"
    assert "--auth-name" not in argv
    assert "--auth-prefix" not in argv

    custom = parse(
        "emit",
        example_spec_path,
        "-o",
        "out.py",
        "--auth-env",
        "MCPFORGE_TOKEN",
        "--auth-header",
        "X-API-Key",
        "--auth-prefix",
        "Token ",
    )
    argv = cli._emit_argv(custom)
    assert argv[argv.index("--auth-name") + 1] == "X-API-Key"
    assert argv[argv.index("--auth-prefix") + 1] == "Token "


def test_emit_command(example_spec_path, tmp_path, monkeypatch, capsys):
    output = tmp_path / "bin" / "run.py"
    assert cli.main(["emit", example_spec_path, "-o", str(output)]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == str(output.resolve())
    assert output.is_file()
    assert stat.S_IMODE(output.stat().st_mode) == 0o755
    script = output.read_text(encoding="utf-8")
    assert script.startswith("#!/usr/bin/env python3\n")
    assert "from mcpforge.cli import main" in script
    assert "pip install -e ." in script
    assert repr(["serve", os.path.abspath(example_spec_path)]) in script
    assert "raise SystemExit(main(" in script

    header_output = tmp_path / "run-header.py"
    assert (
        cli.main(
            ["emit", example_spec_path, "-o", str(header_output), "--header", "X-Test: 1"]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert "embedded in the emitted file" in captured.err
    assert "--header" in header_output.read_text(encoding="utf-8")

    monkeypatch.chdir(os.path.dirname(os.path.dirname(example_spec_path)))
    relative_output = tmp_path / "run-relative.py"
    assert cli.main(["emit", "examples/widgets.json", "-o", str(relative_output)]) == 0
    capsys.readouterr()
    assert os.path.abspath(example_spec_path) in relative_output.read_text(encoding="utf-8")


def test_emit_command_errors(example_spec_path, tmp_path, monkeypatch, capsys):
    output = tmp_path / "run.py"

    assert (
        cli.main(
            ["emit", example_spec_path, "-o", str(output), "--auth-env", "MCPFORGE_MISSING"]
        )
        == 2
    )
    assert "not set or empty" in capsys.readouterr().err
    assert not output.exists()

    assert (
        cli.main(
            [
                "emit",
                example_spec_path,
                "-o",
                str(output),
                "--audit-hmac-env",
                "MCPFORGE_HMAC",
            ]
        )
        == 2
    )
    assert "requires --audit-log" in capsys.readouterr().err

    monkeypatch.setenv("MCPFORGE_HMAC", "key")
    assert (
        cli.main(
            [
                "emit",
                example_spec_path,
                "-o",
                str(output),
                "--audit-log",
                str(tmp_path / "audit.jsonl"),
                "--audit-hmac-env",
                "MCPFORGE_MISSING_HMAC",
            ]
        )
        == 2
    )
    assert "not set or empty" in capsys.readouterr().err

    no_servers = write_spec(tmp_path, "noservers.json", minimal_spec(servers=[]))
    assert cli.main(["emit", no_servers, "-o", str(output)]) == 2
    assert "no API base URL" in capsys.readouterr().err

    assert (
        cli.main(
            [
                "emit",
                example_spec_path,
                "-o",
                str(output),
                "--base-url",
                "http://127.0.0.1:9/v1",
            ]
        )
        == 2
    )
    assert "invalid API base URL" in capsys.readouterr().err

    assert (
        cli.main(
            ["emit", example_spec_path, "-o", str(output), "--header", "Host: evil"]
        )
        == 2
    )
    assert "managed by the HTTP client" in capsys.readouterr().err

    assert (
        cli.main(
            ["emit", example_spec_path, "-o", str(output), "--auth-name", "X-Key"]
        )
        == 2
    )
    assert "require --auth-env" in capsys.readouterr().err


def test_audit_verify_command(tmp_path, monkeypatch, capsys):
    plain_path = tmp_path / "audit.jsonl"
    plain = AuditLog(str(plain_path))
    plain.record(tool="list_widgets", ok=True, duration_ms=1.5, arguments={"limit": 2})
    plain.record(tool="get_widget", ok=False, duration_ms=2.5, arguments={"id": "w1"}, error="boom")

    assert cli.main(["audit-verify", str(plain_path)]) == 0
    output = capsys.readouterr().out
    assert output.startswith("VALID: 2 entries")
    assert "algorithm=sha256" in output

    assert cli.main(["audit-verify", str(plain_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["entries"] == 2
    assert payload["algorithm"] == "sha256"
    assert payload["errors"] == []

    lines = plain_path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["ok"] = False
    lines[0] = json.dumps(tampered, separators=(",", ":"))
    plain_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli.main(["audit-verify", str(plain_path)]) == 1
    output = capsys.readouterr().out
    assert output.startswith("INVALID: 2 entries")
    assert "  - " in output

    assert cli.main(["audit-verify", str(plain_path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    assert payload["errors"]

    hmac_path = tmp_path / "audit-hmac.jsonl"
    hmac_log = AuditLog(str(hmac_path), b"secret")
    hmac_log.record(tool="list_widgets", ok=True, duration_ms=1.0, arguments={})
    monkeypatch.setenv("MCPFORGE_AUDIT_KEY", "secret")
    assert (
        cli.main(["audit-verify", str(hmac_path), "--audit-hmac-env", "MCPFORGE_AUDIT_KEY"])
        == 0
    )
    output = capsys.readouterr().out
    assert "algorithm=hmac-sha256" in output

    assert cli.main(["audit-verify", str(hmac_path)]) == 1
    assert "INVALID" in capsys.readouterr().out

    monkeypatch.delenv("MCPFORGE_AUDIT_KEY")
    assert (
        cli.main(["audit-verify", str(hmac_path), "--audit-hmac-env", "MCPFORGE_AUDIT_KEY"])
        == 2
    )
    assert "not set or empty" in capsys.readouterr().err

    assert cli.main(["audit-verify", str(tmp_path / "missing.jsonl")]) == 2
    assert "could not read audit log" in capsys.readouterr().err


def test_argument_types():
    assert cli._positive_int("3") == 3
    for value in ("0", "-1", "abc"):
        with pytest.raises(argparse.ArgumentTypeError):
            cli._positive_int(value)

    assert cli._nonnegative_int("0") == 0
    assert cli._nonnegative_int("7") == 7
    for value in ("-1", "abc"):
        with pytest.raises(argparse.ArgumentTypeError):
            cli._nonnegative_int(value)

    assert cli._positive_float("1.5") == 1.5
    for value in ("0", "-1", "nan", "inf", "abc"):
        with pytest.raises(argparse.ArgumentTypeError):
            cli._positive_float(value)


def test_main_errors_and_version(example_spec_path, capsys):
    assert cli.main(["tools", str(example_spec_path)]) == 0
    capsys.readouterr()

    assert cli.main(["tools", "/nonexistent/spec.json"]) == 2
    assert "mcpforge: error:" in capsys.readouterr().err

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert "mcpforge 1.0.0" in capsys.readouterr().out

    with pytest.raises(SystemExit) as excinfo:
        cli.main([])
    assert excinfo.value.code == 2
    capsys.readouterr()

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["serve", example_spec_path, "--max-tools", "0"])
    assert excinfo.value.code == 2
    capsys.readouterr()


def test_output_schema_warn_mode_hides_schemas_and_round_trips(monkeypatch, capsys):
    document = {
        "openapi": "3.0.3",
        "info": {"title": "Drift", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/item": {
                "get": {
                    "operationId": "getItem",
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object"}}}}},
                }
            }
        },
    }
    monkeypatch.setattr(cli, "load_spec", lambda source, max_bytes: document)
    assert cli.main(["tools", "spec.json", "--json"]) == 0
    strict = json.loads(capsys.readouterr().out)
    assert "outputSchema" in strict["tools"][0]
    assert cli.main(["tools", "spec.json", "--json", "--output-schema", "warn"]) == 0
    warn = json.loads(capsys.readouterr().out)
    assert "outputSchema" not in warn["tools"][0]
    args = parse("serve", "spec.json", "--output-schema", "warn")
    _, core, _ = cli._build_runtime(args)
    assert core.output_schema_mode == "warn"
    assert parse("serve", "spec.json").output_schema == "strict"
    emit_args = parse("emit", "https://example.com/openapi.json", "-o", "out.py", "--output-schema", "warn")
    assert cli._emit_argv(emit_args)[-2:] == ["--output-schema", "warn"]
