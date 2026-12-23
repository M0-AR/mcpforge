from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
import urllib.parse
from typing import Sequence

from . import __version__
from .audit import AuditLog, verify_file
from .doctor import Finding, format_finding, has_failures, run_live, run_static
from .errors import AuditError, McpForgeError, SpecError, UpstreamError
from .http_server import HttpServerConfig, serve_http
from .protocol import (
    McpServerCore,
    auth_allowed_for,
)
from .spec import MAX_SPEC_BYTES, load_spec, normalize_spec
from .stdio_server import serve_stdio
from .tools import ToolCatalog, build_catalog
from .upstream import (
    AuthConfig,
    CallerOptions,
    FORBIDDEN_REQUEST_HEADERS,
    execute_tool,
    validate_upstream_url,
)

HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
MCP_PATH_RE = re.compile(r"^/[A-Za-z0-9._~\-/]*$")


class CliError(McpForgeError):
    pass


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return number


def _nonnegative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return number


def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not (number > 0) or number != number or number == float("inf"):
        raise argparse.ArgumentTypeError("must be a finite number > 0")
    return number


def _add_common(parser: argparse.ArgumentParser, spec_help: str = "OpenAPI/Swagger spec path or URL") -> None:
    parser.add_argument("spec", help=spec_help)
    parser.add_argument("--max-spec-bytes", type=_positive_int, default=MAX_SPEC_BYTES, metavar="BYTES", help=f"Maximum spec file or download size in bytes (default {MAX_SPEC_BYTES})")
    parser.add_argument("--base-url", help="Override the API base URL from the spec")
    parser.add_argument("--name", help="MCP server name (defaults to a slug of info.title)")
    parser.add_argument("--instructions", help="Server instructions returned to clients")
    parser.add_argument("--include", action="append", default=None, metavar="REGEX", help="Only expose operations matching name/path/operationId")
    parser.add_argument("--exclude", action="append", default=None, metavar="REGEX", help="Exclude operations matching name/path/operationId")
    parser.add_argument("--methods", help="Comma-separated HTTP methods to expose (e.g. get,post)")
    parser.add_argument("--tag", action="append", default=None, metavar="TAG", help="Only expose operations with this OpenAPI tag")
    parser.add_argument("--max-tools", type=_positive_int, default=None, help="Expose at most this many tools")
    parser.add_argument("--allow-http", action="store_true", help="Allow plain http upstream URLs (local development only)")
    parser.add_argument("--allow-private-hosts", action="store_true", help="Allow upstream hosts resolving to private/loopback IPs")
    parser.add_argument("--allow-host", action="append", default=None, metavar="HOST", help="Restrict upstream hosts (repeatable; supports *.example.com)")
    parser.add_argument("--allow-redirects", action="store_true", help="Follow upstream redirects after re-validating each hop")
    parser.add_argument("--upstream-timeout", type=_positive_float, default=30.0, metavar="SECONDS", help="Upstream request timeout (default 30)")
    parser.add_argument("--max-response-bytes", type=_positive_int, default=524288, metavar="BYTES", help="Maximum upstream response body size (default 524288)")
    parser.add_argument("--auth-env", metavar="ENV", help="Environment variable holding the upstream credential")
    parser.add_argument("--auth-in", choices=("header", "query", "cookie"), default="header", help="Where to inject the credential (default header)")
    parser.add_argument("--auth-name", metavar="NAME", help="Header/query/cookie name for the credential")
    parser.add_argument("--auth-prefix", default=None, metavar="PREFIX", help="Prefix before the credential (default 'Bearer ' for Authorization header)")
    parser.add_argument("--auth-header", metavar="HEADER", help="Alias for --auth-in header --auth-name HEADER")
    parser.add_argument("--header", action="append", default=None, metavar="'Name: value'", help="Extra upstream request header (repeatable)")
    parser.add_argument("--audit-log", metavar="FILE", help="Append a tamper-evident JSONL audit log of tools/call events")
    parser.add_argument("--audit-hmac-env", metavar="ENV", help="Environment variable holding an HMAC key for the audit log")
    parser.add_argument("--list-ttl-ms", type=_nonnegative_int, default=300000, metavar="MS", help="tools/list and discover cache TTL in milliseconds (default 300000)")
    parser.add_argument(
        "--output-schema",
        choices=("strict", "warn"),
        default="strict",
        help="strict (default): a response that breaks the spec's response schema is a tool error. "
        "warn: for specs that disagree with their own API; outputSchema is not advertised and such "
        "responses are returned with a warning",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcpforge",
        description="Turn an OpenAPI/Swagger spec into a ready-to-run MCP server (stdio or Streamable HTTP).",
    )
    parser.add_argument("--version", action="version", version=f"mcpforge {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="Run the MCP server over stdio or HTTP")
    _add_common(serve)
    serve.add_argument(
        "--http",
        nargs="?",
        const="127.0.0.1:8765",
        default=None,
        metavar="HOST:PORT",
        help="Serve Streamable HTTP instead of stdio (default 127.0.0.1:8765)",
    )
    serve.add_argument("--http-token-env", metavar="ENV", help="Env var with a static bearer token protecting the HTTP endpoint")
    serve.add_argument("--mcp-path", default="/mcp", help="HTTP path for the MCP endpoint (default /mcp)")
    serve.add_argument("--allow-insecure-bind", action="store_true", help="Allow binding HTTP on a non-loopback address without a token")
    serve.add_argument("--allow-origin", action="append", default=None, metavar="ORIGIN", help="Allow this browser Origin header (repeatable)")
    serve.add_argument("--tls-cert", metavar="FILE", help="TLS certificate file for HTTPS")
    serve.add_argument("--tls-key", metavar="FILE", help="TLS private key file for HTTPS")
    serve.set_defaults(func=cmd_serve)

    tools = subparsers.add_parser("tools", help="List generated MCP tools without starting a server")
    _add_common(tools)
    tools.add_argument("--json", action="store_true", help="Output full tool definitions as JSON")
    tools.set_defaults(func=cmd_tools)

    doctor = subparsers.add_parser("doctor", help="Run static and live review-readiness checks")
    _add_common(doctor)
    doctor.add_argument("--url", metavar="URL", help="Live MCP endpoint URL (e.g. http://127.0.0.1:8765/mcp)")
    doctor.add_argument("--expect-auth", action="store_true", help="Require the live endpoint to reject unauthenticated requests")
    doctor.add_argument("--bearer-env", metavar="ENV", help="Env var holding a bearer token for live checks")
    doctor.add_argument("--live-timeout", type=_positive_float, default=10.0, metavar="SECONDS", help="Timeout for live HTTP checks (default 10)")
    doctor.add_argument("--json", action="store_true", help="Output findings as JSON")
    doctor.set_defaults(func=cmd_doctor)

    emit = subparsers.add_parser("emit", help="Emit an executable launcher script that runs the server over stdio")
    _add_common(emit)
    emit.add_argument("-o", "--output", required=True, metavar="FILE", help="Output launcher path")
    emit.set_defaults(func=cmd_emit)

    audit_verify = subparsers.add_parser("audit-verify", help="Verify the hash chain of an audit log")
    audit_verify.add_argument("file", help="Audit log JSONL file")
    audit_verify.add_argument("--audit-hmac-env", metavar="ENV", help="Env var holding the HMAC key used for the log")
    audit_verify.add_argument("--json", action="store_true", help="Output JSON")
    audit_verify.set_defaults(func=cmd_audit_verify)
    return parser


def _parse_header_args(items: list[str] | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in items or []:
        if ":" not in item:
            raise CliError(f"invalid --header {item!r}; expected 'Name: value'")
        name, value = item.split(":", 1)
        name = name.strip()
        value = value.strip()
        if not HEADER_NAME_RE.fullmatch(name):
            raise CliError(f"invalid --header name: {name!r}")
        if any(ch in value for ch in ("\r", "\n", "\x00")):
            raise CliError(f"--header {name!r} contains a newline or NUL byte")
        if name.lower() in FORBIDDEN_REQUEST_HEADERS:
            raise CliError(f"--header {name!r} is managed by the HTTP client and cannot be set")
        for existing in [key for key in headers if key.lower() == name.lower()]:
            del headers[existing]
        headers[name] = value
    return headers


def _canonical_auth_settings(args) -> tuple[str, str, str | None]:
    location = args.auth_in
    name = args.auth_name
    if args.auth_header:
        if args.auth_name and args.auth_name.lower() != args.auth_header.lower():
            raise CliError("--auth-header conflicts with --auth-name")
        if location != "header":
            raise CliError("--auth-header conflicts with --auth-in")
        location = "header"
        name = args.auth_header
    if name is None:
        name = {
            "header": "Authorization",
            "query": "api_key",
            "cookie": "sessionid",
        }[location]
    if not name or any(ch in name for ch in ("\r", "\n", "\x00")):
        raise CliError("invalid --auth-name")
    if location == "header" and not HEADER_NAME_RE.fullmatch(name):
        raise CliError(f"invalid --auth-name for a header: {name!r}")
    if location == "cookie" and not HEADER_NAME_RE.fullmatch(name):
        raise CliError(f"invalid cookie name: {name!r}")
    return location, name, args.auth_prefix


def _require_no_auth_without_env(args) -> None:
    auth_requested = bool(args.auth_header or args.auth_name or args.auth_prefix is not None)
    if args.auth_in != "header":
        auth_requested = True
    if auth_requested and not args.auth_env:
        raise CliError("--auth-name/--auth-prefix/--auth-header/--auth-in require --auth-env")


def _resolve_auth(args) -> AuthConfig | None:
    _require_no_auth_without_env(args)
    if args.auth_env:
        location, name, prefix_setting = _canonical_auth_settings(args)
    else:
        return None
    raw_value = os.environ.get(args.auth_env)
    if raw_value is None or raw_value == "":
        raise CliError(
            f"environment variable {args.auth_env} (from --auth-env) is not set or empty"
        )
    if any(ch in raw_value for ch in ("\r", "\n", "\x00")):
        raise CliError(f"environment variable {args.auth_env} contains a newline or NUL byte")
    if location == "header" and not HEADER_NAME_RE.fullmatch(name):
        raise CliError(f"invalid credential header name: {name!r}")
    if prefix_setting is None:
        prefix = "Bearer " if location == "header" and name.lower() == "authorization" else ""
    else:
        if any(ch in prefix_setting for ch in ("\r", "\n", "\x00")):
            raise CliError("--auth-prefix contains a newline or NUL byte")
        prefix = prefix_setting
    return AuthConfig(location=location, name=name, value=raw_value, prefix=prefix)


def _parse_methods(value: str | None) -> list[str] | None:
    if value is None:
        return None
    methods = [item.strip().lower() for item in value.split(",") if item.strip()]
    if not methods:
        raise CliError("--methods must list at least one HTTP method")
    return methods


def _load_catalog(args) -> ToolCatalog:
    raw = load_spec(args.spec, max_bytes=args.max_spec_bytes)
    spec, base_url = normalize_spec(raw, args.base_url, source=args.spec)
    catalog = build_catalog(
        spec,
        base_url,
        name=args.name,
        instructions=args.instructions,
        include=args.include,
        exclude=args.exclude,
        methods=_parse_methods(args.methods),
        tags=args.tag,
        max_tools=args.max_tools,
    )
    if getattr(args, "output_schema", "strict") == "warn":
        # A schema the server will not enforce must not be advertised: MCP
        # clients reject structured content that breaks an advertised schema.
        for tool in catalog.tools:
            tool.advertise_output_schema = False
    return catalog


def _print_warnings(catalog: ToolCatalog) -> None:
    for warning in catalog.warnings:
        print(f"mcpforge: warning: {warning}", file=sys.stderr)


def _resolve_audit(args) -> AuditLog:
    if args.audit_hmac_env and not args.audit_log:
        raise CliError("--audit-hmac-env requires --audit-log")
    hmac_key = None
    if args.audit_hmac_env:
        raw_key = os.environ.get(args.audit_hmac_env)
        if raw_key is None or raw_key == "":
            raise CliError(
                f"environment variable {args.audit_hmac_env} (from --audit-hmac-env) is not set or empty"
            )
        hmac_key = raw_key.encode("utf-8")
    if not args.audit_log:
        return AuditLog(None)
    return AuditLog(args.audit_log, hmac_key)


def _parse_bind(value: str) -> tuple[str, int]:
    text = value.strip()
    if not text:
        raise CliError("--http requires HOST:PORT or PORT")
    if text.isdigit():
        host, port_text = "127.0.0.1", text
    elif text.startswith("["):
        match = re.fullmatch(r"\[([^\]]+)\]:(\d+)", text)
        if not match:
            raise CliError(f"invalid --http address: {value!r}")
        host, port_text = match.group(1), match.group(2)
    elif ":" in text:
        host, port_text = text.rsplit(":", 1)
        host = host or "127.0.0.1"
    else:
        raise CliError(f"invalid --http address: {value!r}; expected HOST:PORT")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise CliError(f"invalid port in --http: {port_text!r}") from exc
    if not 0 <= port <= 65535:
        raise CliError("--http port must be between 0 and 65535")
    if any(ch.isspace() for ch in host) or "/" in host:
        raise CliError(f"invalid --http host: {host!r}")
    return host.strip("[]"), port


def _is_loopback_host(host: str) -> bool:
    candidate = host.strip().strip("[]").lower()
    if candidate == "localhost" or candidate.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def _normalize_origins(origins: list[str] | None) -> tuple[str, ...]:
    normalized = []
    for item in origins or []:
        text = item.strip()
        if text == "*":
            raise CliError("--allow-origin '*' is not allowed; list explicit origins")
        parsed = urllib.parse.urlsplit(text)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise CliError(f"invalid --allow-origin value: {item!r}")
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in normalized:
            normalized.append(origin)
    return tuple(normalized)


def _build_runtime(args) -> tuple[ToolCatalog, McpServerCore, list[str]]:
    catalog = _load_catalog(args)
    _print_warnings(catalog)
    if not catalog.base_url:
        raise CliError(
            "no API base URL; pass --base-url or declare servers[0].url in the spec"
        )
    auth = _resolve_auth(args)
    extra_headers = _parse_header_args(args.header)
    options = CallerOptions(
        timeout=args.upstream_timeout,
        max_response_bytes=args.max_response_bytes,
        allow_http=args.allow_http,
        allow_private_hosts=args.allow_private_hosts,
        allow_hosts=tuple(args.allow_host or ()),
        allow_redirects=args.allow_redirects,
        extra_headers=extra_headers,
        auth=auth,
    )
    try:
        validate_upstream_url(catalog.base_url, options, resolve_dns=False)
    except UpstreamError as exc:
        raise CliError(f"invalid API base URL: {exc}") from exc
    audit = _resolve_audit(args)

    def caller(binding, arguments):
        allowed = auth_allowed_for(binding, catalog, auth)
        return execute_tool(binding, arguments, options, auth_allowed=allowed)

    core = McpServerCore(
        catalog,
        caller,
        audit=audit,
        list_ttl_ms=args.list_ttl_ms,
        output_schema_mode=args.output_schema,
    )
    return catalog, core, list(catalog.warnings)


def cmd_serve(args) -> int:
    catalog, core, _ = _build_runtime(args)
    if args.http is None:
        if args.http_token_env or args.allow_insecure_bind or args.allow_origin or args.tls_cert or args.tls_key:
            raise CliError("--http-token-env/--allow-insecure-bind/--allow-origin/--tls-* require --http")
        if args.mcp_path != "/mcp":
            raise CliError("--mcp-path requires --http")
        return serve_stdio(core)
    host, port = _parse_bind(args.http)
    token = None
    if args.http_token_env:
        value = os.environ.get(args.http_token_env)
        if value is None or value == "":
            raise CliError(
                f"environment variable {args.http_token_env} (from --http-token-env) is not set or empty"
            )
        if any(ch in value for ch in ("\r", "\n", "\x00")):
            raise CliError(f"environment variable {args.http_token_env} contains a newline or NUL byte")
        token = value
    if not _is_loopback_host(host) and not token and not args.allow_insecure_bind:
        raise CliError(
            f"refusing to bind HTTP on non-loopback address {host!r} without --http-token-env; "
            "set a bearer token or pass --allow-insecure-bind"
        )
    origins = _normalize_origins(args.allow_origin)
    if bool(args.tls_cert) != bool(args.tls_key):
        raise CliError("--tls-cert and --tls-key must be provided together")
    if args.tls_cert:
        for label, path in (("--tls-cert", args.tls_cert), ("--tls-key", args.tls_key)):
            if not os.path.isfile(path):
                raise CliError(f"{label} file not found: {path}")
    mcp_path = args.mcp_path.strip()
    if not mcp_path.startswith("/"):
        mcp_path = "/" + mcp_path
    if len(mcp_path) > 1:
        mcp_path = mcp_path.rstrip("/")
    if not MCP_PATH_RE.fullmatch(mcp_path) or ".." in mcp_path:
        raise CliError(f"invalid --mcp-path: {args.mcp_path!r}")
    config = HttpServerConfig(
        host=host,
        port=port,
        mcp_path=mcp_path,
        token=token,
        allowed_origins=origins,
        tls_cert=args.tls_cert,
        tls_key=args.tls_key,
    )
    return serve_http(core, config)


def cmd_tools(args) -> int:
    catalog = _load_catalog(args)
    _print_warnings(catalog)
    if args.json:
        payload = {
            "name": catalog.name,
            "title": catalog.title,
            "version": catalog.version,
            "base_url": catalog.base_url,
            "instructions": catalog.instructions,
            "warnings": catalog.warnings,
            "tool_count": len(catalog.tools),
            "tools": catalog.to_mcp_tools(),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"{catalog.title} ({catalog.version}) - {len(catalog.tools)} tools")
    print(f"Base URL: {catalog.base_url or '(not set)'}")
    if catalog.warnings:
        for warning in catalog.warnings:
            print(f"Warning: {warning}")
    if not catalog.tools:
        print("No tools matched the selection.")
        return 0
    rows = []
    for tool in catalog.tools:
        access = "read" if tool.annotations.get("readOnlyHint") else "write"
        output = "structured" if tool.output_schema is not None else "text"
        description = " ".join(tool.description.split())
        if len(description) > 72:
            description = description[:69].rstrip() + "..."
        rows.append(
            (
                tool.name,
                tool.method,
                tool.path,
                access,
                output,
                str(len(tool.params) + (1 if tool.body_arg else 0)),
                description,
            )
        )
    headers = ("NAME", "METHOD", "PATH", "ACCESS", "OUTPUT", "ARGS", "DESCRIPTION")
    widths = [
        max(len(headers[index]), max(len(row[index]) for row in rows))
        for index in range(len(headers))
    ]
    print("  ".join(headers[index].ljust(widths[index]) for index in range(len(headers))))
    for row in rows:
        print("  ".join(row[index].ljust(widths[index]) for index in range(len(headers))).rstrip())
    return 0


def _summarize(findings: list[Finding]) -> dict[str, int]:
    summary = {"pass": 0, "warn": 0, "fail": 0, "info": 0, "skip": 0}
    for item in findings:
        key = item.level.lower()
        if key in summary:
            summary[key] += 1
    return summary


def cmd_doctor(args) -> int:
    catalog = _load_catalog(args)
    auth = _resolve_auth(args)
    if args.bearer_env and not args.url:
        raise CliError("--bearer-env requires --url")
    if args.expect_auth and not args.url:
        raise CliError("--expect-auth requires --url")
    token = None
    if args.bearer_env:
        value = os.environ.get(args.bearer_env)
        if value is None or value == "":
            raise CliError(
                f"environment variable {args.bearer_env} (from --bearer-env) is not set or empty"
            )
        token = value
    static_findings = run_static(
        catalog,
        allow_http=args.allow_http,
        allow_private_hosts=args.allow_private_hosts,
        allow_hosts=tuple(args.allow_host or ()),
        auth=auth,
    )
    live_findings: list[Finding] | None = None
    if args.url:
        live_findings = run_live(
            args.url,
            token=token,
            expect_auth=args.expect_auth,
            timeout=args.live_timeout,
        )
    all_findings = static_findings + (live_findings or [])
    ok = not has_failures(all_findings)
    if args.json:
        payload = {
            "ok": ok,
            "summary": _summarize(all_findings),
            "static": [item.to_dict() for item in static_findings],
            "live": [item.to_dict() for item in live_findings] if live_findings is not None else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    print(f"mcpforge doctor: {catalog.title} ({len(catalog.tools)} tools)")
    print("Static checks:")
    for item in static_findings:
        print("  " + format_finding(item))
    if live_findings is not None:
        print(f"Live checks ({args.url}):")
        for item in live_findings:
            print("  " + format_finding(item))
    summary = _summarize(all_findings)
    print(
        f"Summary: {summary['pass']} passed, {summary['warn']} warnings, "
        f"{summary['fail']} failed, {summary['info']} info, {summary['skip']} skipped"
    )
    return 0 if ok else 1


def _emit_argv(args) -> list[str]:
    spec_ref = args.spec
    if not re.match(r"^https?://", spec_ref, re.I):
        spec_ref = os.path.abspath(spec_ref)
    argv = ["serve", spec_ref]
    if args.max_spec_bytes != MAX_SPEC_BYTES:
        argv += ["--max-spec-bytes", str(args.max_spec_bytes)]
    if args.base_url:
        argv += ["--base-url", args.base_url]
    if args.name:
        argv += ["--name", args.name]
    if args.instructions is not None:
        argv += ["--instructions", args.instructions]
    for pattern in args.include or []:
        argv += ["--include", pattern]
    for pattern in args.exclude or []:
        argv += ["--exclude", pattern]
    if args.methods:
        argv += ["--methods", args.methods]
    for tag in args.tag or []:
        argv += ["--tag", tag]
    if args.max_tools is not None:
        argv += ["--max-tools", str(args.max_tools)]
    if args.allow_http:
        argv.append("--allow-http")
    if args.allow_private_hosts:
        argv.append("--allow-private-hosts")
    for host in args.allow_host or []:
        argv += ["--allow-host", host]
    if args.allow_redirects:
        argv.append("--allow-redirects")
    if args.upstream_timeout != 30.0:
        argv += ["--upstream-timeout", str(args.upstream_timeout)]
    if args.max_response_bytes != 524288:
        argv += ["--max-response-bytes", str(args.max_response_bytes)]
    if args.auth_env:
        location, name, prefix = _canonical_auth_settings(args)
        argv += ["--auth-env", args.auth_env]
        if location != "header":
            argv += ["--auth-in", location]
        if name != ("Authorization" if location == "header" else {"query": "api_key", "cookie": "sessionid"}[location]):
            argv += ["--auth-name", name]
        if prefix is not None:
            argv += ["--auth-prefix", prefix]
    for item in args.header or []:
        argv += ["--header", item]
    if args.audit_log:
        argv += ["--audit-log", os.path.abspath(args.audit_log)]
    if args.audit_hmac_env:
        argv += ["--audit-hmac-env", args.audit_hmac_env]
    if args.list_ttl_ms != 300000:
        argv += ["--list-ttl-ms", str(args.list_ttl_ms)]
    if args.output_schema != "strict":
        argv += ["--output-schema", args.output_schema]
    return argv


def cmd_emit(args) -> int:
    if args.audit_hmac_env and not args.audit_log:
        raise CliError("--audit-hmac-env requires --audit-log")
    if args.audit_hmac_env:
        _resolve_hmac_key(args.audit_hmac_env)
    if args.auth_env and os.environ.get(args.auth_env) in (None, ""):
        raise CliError(
            f"environment variable {args.auth_env} (from --auth-env) is not set or empty"
        )
    _require_no_auth_without_env(args)
    if args.auth_env:
        _canonical_auth_settings(args)
    catalog = _load_catalog(args)
    if not catalog.base_url:
        raise CliError(
            "no API base URL; pass --base-url or declare servers[0].url in the spec"
        )
    options = CallerOptions(
        allow_http=args.allow_http,
        allow_private_hosts=args.allow_private_hosts,
        allow_hosts=tuple(args.allow_host or ()),
    )
    try:
        validate_upstream_url(catalog.base_url, options, resolve_dns=False)
    except UpstreamError as exc:
        raise CliError(f"invalid API base URL: {exc}") from exc
    _parse_header_args(args.header)
    if args.header:
        print(
            "mcpforge: warning: --header values are embedded in the emitted file; "
            "prefer --auth-env for secrets",
            file=sys.stderr,
        )
    argv = _emit_argv(args)
    output = args.output
    parent = os.path.dirname(os.path.abspath(output))
    try:
        os.makedirs(parent, exist_ok=True)
    except OSError as exc:
        raise CliError(f"could not create output directory: {exc}") from exc
    script = (
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "try:\n"
        "    from mcpforge.cli import main\n"
        "except ImportError:\n"
        "    sys.stderr.write('mcpforge is not installed; install it with: pip install -e .\\n')\n"
        "    raise SystemExit(2)\n"
        "if __name__ == '__main__':\n"
        f"    raise SystemExit(main({argv!r}))\n"
    )
    try:
        with open(output, "w", encoding="utf-8") as handle:
            handle.write(script)
        os.chmod(output, 0o755)
    except OSError as exc:
        raise CliError(f"could not write launcher {output!r}: {exc}") from exc
    print(os.path.abspath(output))
    return 0


def _resolve_hmac_key(env_name: str | None) -> bytes | None:
    if not env_name:
        return None
    value = os.environ.get(env_name)
    if value is None or value == "":
        raise CliError(
            f"environment variable {env_name} (from --audit-hmac-env) is not set or empty"
        )
    return value.encode("utf-8")


def cmd_audit_verify(args) -> int:
    key = _resolve_hmac_key(args.audit_hmac_env)
    result = verify_file(args.file, key)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        if result.valid:
            print(
                f"VALID: {result.entries} entries, algorithm={result.algorithm}, "
                f"last_hash={result.last_hash}, file={result.path}"
            )
        else:
            print(
                f"INVALID: {result.entries} entries, {len(result.errors)} problem(s), file={result.path}"
            )
            for error in result.errors:
                print(f"  - {error}")
    return 0 if result.valid else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return args.func(args)
    except (CliError, SpecError, UpstreamError, AuditError, McpForgeError) as exc:
        print(f"mcpforge: error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130
