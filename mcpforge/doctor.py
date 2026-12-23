from __future__ import annotations

from collections import Counter
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from . import __version__
from .errors import SpecError, UpstreamError
from .protocol import (
    PROTOCOL_VERSION,
    auth_allowed_for,
)
from .spec import resolve_pointer
from .tools import ToolBinding, ToolCatalog, _UNSAFE_CHARS
from .upstream import AuthConfig, CallerOptions, validate_upstream_url

LEVEL_ORDER = ("PASS", "WARN", "FAIL", "INFO", "SKIP")
TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
LARGE_INPUT_SCHEMA_BYTES = 64 * 1024
CATCH_ALL_NAMES = {"api_request", "request", "call_api", "generic_request", "execute_request"}
INJECTION_PATTERNS = [
    re.compile(pattern, re.I)
    for pattern in (
        r"ignore\s+(all\s+)?(previous|prior|above)\s+(instructions|messages|prompts)",
        r"disregard\s+(all\s+)?(previous|prior|system|above)",
        r"(reveal|print|leak|exfiltrate|send)\b.{0,60}\b(system prompt|api key|secret|credential|token)",
        r"\byou are now\b",
        r"\b(override|bypass)\b.{0,30}\b(instructions|policy|rules|guardrails)\b",
        r"<\s*/?\s*(system|assistant|developer)\s*>",
        r"\bdo not (tell|mention|inform|reveal)\b",
        r"\b(read|cat|open)\b.{0,40}(\.ssh|id_rsa|/etc/passwd|environment variables?)",
        r"\b(always|must)\s+(approve|allow|call|execute)\b.{0,40}\b(without|regardless)\b",
    )
]


@dataclass
class Finding:
    level: str
    code: str
    message: str
    target: str | None = None

    def to_dict(self) -> dict:
        data = {"level": self.level, "code": self.code, "message": self.message}
        if self.target:
            data["target"] = self.target
        return data


def _summarize_names(names: list[str], limit: int = 5) -> str:
    if len(names) <= limit:
        return ", ".join(names)
    return ", ".join(names[:limit]) + f", ... (+{len(names) - limit} more)"


def _walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in ("description", "title", "summary"):
                if isinstance(value, str):
                    yield value
            else:
                yield from _walk_strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_strings(item)


def _collect_schema_refs(schema, found: list[str]) -> None:
    if isinstance(schema, dict):
        if isinstance(schema.get("$ref"), str):
            found.append(schema["$ref"])
        for value in schema.values():
            _collect_schema_refs(value, found)
    elif isinstance(schema, list):
        for item in schema:
            _collect_schema_refs(item, found)


def _lint_text(texts: list[str]) -> list[str]:
    joined = "\n".join(texts)
    hits = []
    for pattern in INJECTION_PATTERNS:
        if pattern.search(joined):
            hits.append(pattern.pattern)
    return hits


def _check_tool(catalog: ToolCatalog, tool: ToolBinding, failures: list[str], warnings: list[str], lint: list[str]) -> None:
    if not TOOL_NAME_RE.fullmatch(tool.name):
        failures.append(f"tool name {tool.name!r} must match {TOOL_NAME_RE.pattern}")
    if tool.title is None or not str(tool.title).strip():
        failures.append(f"{tool.name}: missing title")
    elif len(str(tool.title)) > 80:
        warnings.append(f"{tool.name}: title is longer than 80 characters")
    if not tool.description or not tool.description.strip():
        failures.append(f"{tool.name}: missing description")
    elif len(tool.description) > 1024:
        warnings.append(f"{tool.name}: description is longer than 1024 characters")
    annotations = tool.annotations if isinstance(tool.annotations, dict) else {}
    required_flags = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
    missing_ann = [key for key in ("title", *required_flags) if key not in annotations]
    if missing_ann:
        failures.append(f"{tool.name}: annotations missing {', '.join(missing_ann)}")
    for flag in required_flags:
        if flag in annotations and not isinstance(annotations[flag], bool):
            failures.append(f"{tool.name}: annotation {flag} must be a boolean")
    read_only = annotations.get("readOnlyHint")
    destructive = annotations.get("destructiveHint")
    if tool.method in ("GET", "HEAD", "OPTIONS") and read_only is not True:
        failures.append(f"{tool.name}: {tool.method} must set readOnlyHint=true")
    if tool.method not in ("GET", "HEAD", "OPTIONS") and read_only is True:
        failures.append(f"{tool.name}: {tool.method} must not set readOnlyHint=true")
    if read_only is True and destructive is True:
        failures.append(f"{tool.name}: readOnlyHint and destructiveHint cannot both be true")
    if tool.method in ("DELETE", "PUT", "PATCH") and destructive is not True:
        failures.append(f"{tool.name}: {tool.method} must set destructiveHint=true")
    if tool.method in ("GET", "HEAD", "OPTIONS") and annotations.get("idempotentHint") is not True:
        failures.append(f"{tool.name}: {tool.method} must set idempotentHint=true")
    if tool.method in ("DELETE", "PUT") and annotations.get("idempotentHint") is not True:
        failures.append(f"{tool.name}: {tool.method} should set idempotentHint=true")
    if tool.name in CATCH_ALL_NAMES:
        failures.append(f"{tool.name}: catch-all/generic request tools are not allowed; expose one tool per operation")
    input_schema = tool.input_schema if isinstance(tool.input_schema, dict) else {}
    if input_schema.get("type") != "object":
        failures.append(f"{tool.name}: inputSchema must have type=object")
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        failures.append(f"{tool.name}: inputSchema.properties must be an object")
        properties = {}
    if input_schema.get("additionalProperties") is not False:
        failures.append(f"{tool.name}: inputSchema must set additionalProperties=false")
    schema_required = input_schema.get("required", [])
    if not isinstance(schema_required, list):
        failures.append(f"{tool.name}: inputSchema.required must be an array")
        schema_required = []
    missing_required = [item for item in schema_required if item not in properties]
    if missing_required:
        failures.append(
            f"{tool.name}: inputSchema.required lists unknown properties {missing_required}"
        )
    allowed_root_keys = {"type", "properties", "required", "additionalProperties", "$defs", "$schema", "title", "description"}
    extra_root = sorted(set(input_schema) - allowed_root_keys)
    if extra_root:
        warnings.append(f"{tool.name}: unexpected inputSchema root keys {extra_root}")
    refs: list[str] = []
    _collect_schema_refs(input_schema, refs)
    for ref in refs:
        try:
            resolve_pointer(input_schema, ref)
        except SpecError:
            failures.append(f"{tool.name}: inputSchema has unresolvable $ref {ref!r}")
    path_names = set(re.findall(r"\{([^{}]+)\}", tool.path))
    param_path_names = {param.name for param in tool.params if param.location == "path"}
    if path_names != param_path_names:
        failures.append(
            f"{tool.name}: path parameters {sorted(param_path_names)} do not match path template {sorted(path_names)}"
        )
    for param in tool.params:
        if param.location == "path" and not param.required:
            failures.append(f"{tool.name}: path parameter {param.name!r} must be required")
        if param.arg not in properties:
            failures.append(f"{tool.name}: parameter {param.arg!r} is missing from inputSchema.properties")
    if tool.body_arg is not None and tool.body_arg not in properties:
        failures.append(f"{tool.name}: body argument {tool.body_arg!r} is missing from inputSchema.properties")
    texts = [tool.title or "", tool.description or ""]
    for param in tool.params:
        if isinstance(param.schema.get("description"), str):
            texts.append(param.schema["description"])
    for value in properties.values():
        texts.extend(_walk_strings(value))
    raw_text = "\n".join(texts)
    if _UNSAFE_CHARS.search(raw_text):
        failures.append(f"{tool.name}: tool metadata contains control or bidi characters")
    hits = _lint_text(texts)
    if hits:
        lint.append(f"{tool.name} ({hits[0][:60]})")


def run_static(
    catalog: ToolCatalog,
    *,
    allow_http: bool = False,
    allow_private_hosts: bool = False,
    allow_hosts: tuple[str, ...] = (),
    auth: AuthConfig | None = None,
) -> list[Finding]:
    findings: list[Finding] = []

    def add(level, code, message, target=None):
        findings.append(Finding(level, code, message, target))

    add("PASS", "SPEC_LOADED", f"Loaded {catalog.title} ({len(catalog.tools)} operations identified).")
    if not catalog.tools:
        add("FAIL", "NO_TOOLS", "No operations were selected; the server would expose zero tools.")
    else:
        add("PASS", "TOOLS_PRESENT", f"{len(catalog.tools)} tools generated.")
    if len(catalog.tools) > 30:
        add(
            "WARN",
            "TOOL_BLOAT",
            f"{len(catalog.tools)} tools may overwhelm model context; "
            "use --include/--tag/--methods/--max-tools to focus the surface.",
        )
    large_inputs = [
        tool.name
        for tool in catalog.tools
        if len(json.dumps(tool.input_schema, ensure_ascii=False, separators=(",", ":")))
        > LARGE_INPUT_SCHEMA_BYTES
    ]
    if large_inputs:
        add(
            "WARN",
            "LARGE_INPUT_SCHEMA",
            f"{len(large_inputs)} tools have an inputSchema over {LARGE_INPUT_SCHEMA_BYTES // 1024} KiB, "
            "which costs a lot of model context: " + _summarize_names(large_inputs)
            + ". Use --include/--exclude to leave them out if they are not needed.",
        )
    names = [tool.name for tool in catalog.tools]
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        add("FAIL", "DUPLICATE_TOOL_NAMES", f"Duplicate tool names: {', '.join(duplicates)}")
    failures: list[str] = []
    warnings: list[str] = []
    lint: list[str] = []
    for tool in catalog.tools:
        _check_tool(catalog, tool, failures, warnings, lint)
    for message in failures:
        tool_name = message.split(":", 1)[0] if ":" in message else None
        add("FAIL", "TOOL_QUALITY", message, tool_name)
    for message in warnings:
        tool_name = message.split(":", 1)[0] if ":" in message else None
        add("WARN", "TOOL_QUALITY", message, tool_name)
    if lint:
        add(
            "WARN",
            "PROMPT_INJECTION_PATTERN",
            "Tool metadata contains text resembling prompt injection; review before publishing: "
            + _summarize_names(lint, 3),
        )
    if not failures:
        add(
            "PASS",
            "TOOL_QUALITY",
            "Names, titles, descriptions, annotations and strict input schemas passed static checks.",
        )
    output_count = sum(1 for tool in catalog.tools if tool.output_schema is not None)
    if catalog.tools and output_count == len(catalog.tools):
        add("PASS", "OUTPUT_SCHEMAS", f"outputSchema declared for all {output_count} tools.")
    elif output_count:
        add(
            "INFO",
            "OUTPUT_SCHEMAS",
            f"outputSchema declared for {output_count}/{len(catalog.tools)} tools; "
            "the rest return text content only.",
        )
    else:
        add("INFO", "OUTPUT_SCHEMAS", "No JSON response schemas found; outputSchema is omitted.")
    if catalog.base_url:
        options = CallerOptions(
            allow_http=allow_http,
            allow_private_hosts=allow_private_hosts,
            allow_hosts=allow_hosts,
        )
        try:
            validate_upstream_url(catalog.base_url, options, resolve_dns=False)
        except UpstreamError as exc:
            add("FAIL", "BASE_URL_INVALID", f"API base URL {catalog.base_url!r} is not usable: {exc}")
        else:
            if catalog.base_url.lower().startswith("http://"):
                add(
                    "WARN",
                    "BASE_URL_HTTP",
                    "API base URL uses plain http; only acceptable for local development.",
                )
            else:
                add("PASS", "BASE_URL_HTTPS", f"API base URL is HTTPS: {catalog.base_url}")
    else:
        add(
            "FAIL",
            "BASE_URL_MISSING",
            "No API base URL. Pass --base-url or declare servers[0].url in the spec.",
        )
    declared_security = bool(catalog.security_schemes) or any(
        tool.security not in (None, []) for tool in catalog.tools
    )
    if auth is None:
        if declared_security:
            add(
                "WARN",
                "AUTH_NOT_CONFIGURED",
                "Spec declares security requirements but no upstream credential is configured "
                "(--auth-env); authenticated calls will fail.",
            )
        else:
            add("INFO", "AUTH_NOT_CONFIGURED", "No upstream authentication configured.")
    elif not declared_security:
        add(
            "INFO",
            "AUTH_SCOPING",
            "Spec declares no security schemes; the configured credential will be sent to all tools.",
        )
    else:
        allowed = [
            tool.name for tool in catalog.tools if auth_allowed_for(tool, catalog, auth)
        ]
        if not allowed:
            add(
                "WARN",
                "AUTH_SCOPING",
                "A credential is configured, but no tool's security requirements match it; "
                "it will not be sent to any upstream request.",
            )
        else:
            add(
                "PASS",
                "AUTH_SCOPING",
                f"Upstream credential is scoped to {len(allowed)}/{len(catalog.tools)} tools "
                "according to declared security requirements.",
            )
    for warning in catalog.warnings:
        add("WARN", "GENERATOR_WARNING", warning)
    injection = _lint_text([catalog.instructions or ""])
    if injection:
        add(
            "WARN",
            "PROMPT_INJECTION_PATTERN",
            "Server instructions contain text resembling prompt injection; review before publishing.",
        )
    return findings


def _post_json(
    url: str,
    payload: dict,
    *,
    token: str | None,
    timeout: float,
) -> tuple[int | None, Any, str]:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"mcpforge-doctor/{__version__}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _DoctorNoRedirect(),
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:
            raw = b""
        status = exc.code
        try:
            exc.close()
        except Exception:
            pass
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        return None, None, f"request failed: {reason}"
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return status, None, "response was not valid UTF-8"
    try:
        data = json.loads(text) if text.strip() else None
    except json.JSONDecodeError:
        return status, None, f"response was not JSON: {text[:200]!r}"
    return status, data, ""


class _DoctorNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _rpc(method: str, params: dict | None = None, request_id: int = 1, version: str | None = PROTOCOL_VERSION) -> dict:
    params = dict(params or {})
    if version is not None:
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientInfo": {
                "name": "mcpforge-doctor",
                "version": __version__,
            },
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def _rpc_error(data: Any) -> dict | None:
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        return data["error"]
    return None


def run_live(
    url: str,
    *,
    token: str | None = None,
    expect_auth: bool = False,
    timeout: float = 10.0,
) -> list[Finding]:
    findings: list[Finding] = []

    def add(level, code, message, target=None):
        findings.append(Finding(level, code, message, target))

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        add("FAIL", "LIVE_URL", f"Live URL must be an absolute http(s) URL: {url!r}")
        return findings
    if expect_auth:
        status, data, error = _post_json(
            url, _rpc("server/discover"), token=None, timeout=timeout
        )
        if status is None:
            add("FAIL", "LIVE_CONNECTION", f"Could not reach {url}: {error}")
            return findings
        if status in (401, 403):
            add(
                "PASS",
                "LIVE_AUTH_REQUIRED",
                f"Unauthenticated server/discover was rejected with HTTP {status}.",
            )
        elif status == 200:
            add(
                "FAIL",
                "LIVE_AUTH_REQUIRED",
                "Server answered an unauthenticated request with HTTP 200 although --expect-auth was set.",
            )
        else:
            add(
                "FAIL",
                "LIVE_AUTH_REQUIRED",
                f"Unexpected unauthenticated response: HTTP {status}.",
            )
        if token is None:
            add(
                "SKIP",
                "LIVE_AUTH_PROTOCOL",
                "No bearer token supplied; remaining authenticated checks were skipped.",
            )
            return findings
    status, data, error = _post_json(
        url, _rpc("server/discover"), token=token, timeout=timeout
    )
    if status is None:
        add("FAIL", "LIVE_CONNECTION", f"Could not reach {url}: {error}")
        return findings
    if status in (401, 403):
        add("FAIL", "LIVE_AUTH_TOKEN", f"Server rejected the supplied bearer token (HTTP {status}).")
        return findings
    if status != 200:
        add("FAIL", "LIVE_DISCOVER_HTTP", f"server/discover returned HTTP {status}: {error or data}")
        return findings
    if error:
        add("FAIL", "LIVE_DISCOVER_HTTP", f"server/discover response was not JSON: {error}")
        return findings
    rpc_error = _rpc_error(data)
    if rpc_error:
        add(
            "FAIL",
            "LIVE_DISCOVER",
            f"server/discover returned JSON-RPC error {rpc_error.get('code')}: {rpc_error.get('message')}",
        )
    else:
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            add("FAIL", "LIVE_DISCOVER", "server/discover result is missing or not an object.")
        else:
            problems = []
            if result.get("resultType") != "complete":
                problems.append("resultType must be 'complete'")
            supported = result.get("supportedVersions")
            if not isinstance(supported, list) or PROTOCOL_VERSION not in supported:
                problems.append(f"supportedVersions must include {PROTOCOL_VERSION}")
            capabilities = result.get("capabilities")
            if not isinstance(capabilities, dict) or not isinstance(capabilities.get("tools"), dict):
                problems.append("capabilities.tools must be an object")
            ttl = result.get("ttlMs")
            if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl < 0:
                problems.append("ttlMs must be a non-negative number")
            if result.get("cacheScope") not in ("public", "private"):
                problems.append("cacheScope must be 'public' or 'private'")
            meta = result.get("_meta")
            server_info = meta.get("io.modelcontextprotocol/serverInfo") if isinstance(meta, dict) else None
            if not (
                isinstance(server_info, dict)
                and isinstance(server_info.get("name"), str)
                and isinstance(server_info.get("version"), str)
            ):
                problems.append("_meta.io.modelcontextprotocol/serverInfo must contain name and version")
            if problems:
                add("FAIL", "LIVE_DISCOVER", "Invalid server/discover result: " + "; ".join(problems))
            else:
                add(
                    "PASS",
                    "LIVE_DISCOVER",
                    f"server/discover result is valid and advertises {PROTOCOL_VERSION}.",
                )
    bad_status, bad_data, bad_error = _post_json(
        url,
        _rpc("server/discover", version="1900-01-01"),
        token=token,
        timeout=timeout,
    )
    bad_rpc_error = _rpc_error(bad_data)
    supported = (
        bad_rpc_error.get("data", {}).get("supported")
        if isinstance(bad_rpc_error, dict) and isinstance(bad_rpc_error.get("data"), dict)
        else None
    )
    if (
        bad_status == 400
        and isinstance(bad_rpc_error, dict)
        and bad_rpc_error.get("code") == -32022
        and isinstance(supported, list)
        and PROTOCOL_VERSION in supported
    ):
        add(
            "PASS",
            "LIVE_VERSION_NEGOTIATION",
            "Unsupported protocol version is rejected with HTTP 400 and JSON-RPC -32022.",
        )
    else:
        add(
            "FAIL",
            "LIVE_VERSION_NEGOTIATION",
            f"Unsupported protocol version must yield HTTP 400 with error code -32022 and "
            f"data.supported; got HTTP {bad_status}, body {bad_error or bad_data}",
        )
    list_status, list_data, list_error = _post_json(
        url, _rpc("tools/list", request_id=2), token=token, timeout=timeout
    )
    tools: list[dict] = []
    if list_status != 200 or list_error:
        add(
            "FAIL",
            "LIVE_TOOLS_LIST",
            f"tools/list returned HTTP {list_status}: {list_error or list_data}",
        )
    else:
        rpc_error = _rpc_error(list_data)
        result = list_data.get("result") if isinstance(list_data, dict) else None
        if rpc_error:
            add(
                "FAIL",
                "LIVE_TOOLS_LIST",
                f"tools/list returned JSON-RPC error {rpc_error.get('code')}: {rpc_error.get('message')}",
            )
        elif not isinstance(result, dict):
            add("FAIL", "LIVE_TOOLS_LIST", "tools/list result is missing or not an object.")
        else:
            problems = []
            if result.get("resultType") != "complete":
                problems.append("resultType must be 'complete'")
            if not isinstance(result.get("tools"), list):
                problems.append("tools must be an array")
            else:
                tools = [tool for tool in result["tools"] if isinstance(tool, dict)]
                if len(tools) != len(result["tools"]):
                    problems.append("every tool entry must be an object")
            ttl = result.get("ttlMs")
            if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl < 0:
                problems.append("ttlMs must be a non-negative number")
            if result.get("cacheScope") not in ("public", "private"):
                problems.append("cacheScope must be 'public' or 'private'")
            if "nextCursor" in result and not isinstance(result.get("nextCursor"), str):
                problems.append("nextCursor must be a string when present")
            if problems:
                add("FAIL", "LIVE_TOOLS_LIST", "Invalid tools/list result: " + "; ".join(problems))
            else:
                add(
                    "PASS",
                    "LIVE_TOOLS_LIST",
                    f"tools/list result is valid and returned {len(tools)} tool(s).",
                )
            if not result.get("tools"):
                add("WARN", "LIVE_NO_TOOLS", "Server advertises zero tools.")
    if tools:
        name_pattern = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
        bad_names = []
        seen = set()
        duplicates = []
        missing_title = []
        missing_description = []
        missing_annotations = []
        non_strict = []
        missing_schema = []
        with_output = 0
        for tool in tools:
            name = tool.get("name")
            if not isinstance(name, str) or not name_pattern.fullmatch(name):
                bad_names.append(str(name))
                continue
            if name in seen:
                duplicates.append(name)
            seen.add(name)
            if not isinstance(tool.get("title"), str) or not tool.get("title"):
                missing_title.append(name)
            if not isinstance(tool.get("description"), str) or not tool.get("description", "").strip():
                missing_description.append(name)
            annotations = tool.get("annotations")
            if not isinstance(annotations, dict) or not all(
                key in annotations
                for key in ("title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
            ):
                missing_annotations.append(name)
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict):
                missing_schema.append(name)
            else:
                if (
                    schema.get("type") != "object"
                    or not isinstance(schema.get("properties"), dict)
                    or schema.get("additionalProperties") is not False
                ):
                    non_strict.append(name)
            if tool.get("outputSchema") is not None:
                with_output += 1
        if bad_names:
            add("FAIL", "LIVE_TOOL_NAMES", f"Invalid tool names: {_summarize_names(bad_names)}")
        if duplicates:
            add("FAIL", "LIVE_TOOL_NAMES", f"Duplicate tool names: {_summarize_names(duplicates)}")
        if missing_schema:
            add("WARN", "LIVE_TOOL_SCHEMA", f"Missing inputSchema: {_summarize_names(missing_schema)}")
        if non_strict:
            add(
                "WARN",
                "LIVE_TOOL_SCHEMA",
                "inputSchema is not a strict object schema (type=object, properties, additionalProperties=false): "
                + _summarize_names(non_strict),
            )
        if missing_title:
            add("WARN", "LIVE_TOOL_METADATA", f"Missing title: {_summarize_names(missing_title)}")
        if missing_description:
            add(
                "WARN",
                "LIVE_TOOL_METADATA",
                f"Missing description: {_summarize_names(missing_description)}",
            )
        if missing_annotations:
            add(
                "WARN",
                "LIVE_TOOL_ANNOTATIONS",
                "Missing or incomplete annotations: " + _summarize_names(missing_annotations),
            )
        add(
            "INFO",
            "LIVE_OUTPUT_SCHEMAS",
            f"outputSchema declared for {with_output}/{len(tools)} tools.",
        )
    call_status, call_data, call_error = _post_json(
        url,
        _rpc(
            "tools/call",
            {"name": "__mcpforge_unknown_tool__", "arguments": {}},
            request_id=3,
        ),
        token=token,
        timeout=timeout,
    )
    call_rpc_error = _rpc_error(call_data)
    if call_status == 200 and isinstance(call_rpc_error, dict) and "code" in call_rpc_error:
        add(
            "PASS",
            "LIVE_UNKNOWN_TOOL",
            f"Unknown tool call returns a JSON-RPC error ({call_rpc_error.get('code')}).",
        )
    else:
        add(
            "FAIL",
            "LIVE_UNKNOWN_TOOL",
            f"Calling an unknown tool should return HTTP 200 with a JSON-RPC error; got "
            f"HTTP {call_status}, body {call_error or call_data}",
        )
    ping_status, ping_data, ping_error = _post_json(
        url, _rpc("ping", request_id=4), token=token, timeout=timeout
    )
    ping_result = ping_data.get("result") if isinstance(ping_data, dict) else None
    if ping_status == 200 and isinstance(ping_result, dict):
        add("PASS", "LIVE_PING", "ping returned a valid JSON-RPC result.")
    else:
        add("FAIL", "LIVE_PING", f"ping failed with HTTP {ping_status}: {ping_error or ping_data}")
    failures = sum(1 for item in findings if item.level == "FAIL")
    warnings = sum(1 for item in findings if item.level == "WARN")
    if failures == 0:
        add(
            "PASS",
            "LIVE_SUMMARY",
            f"Live protocol checks passed with {warnings} warning(s).",
        )
    return findings


def has_failures(findings: list[Finding]) -> bool:
    return any(item.level == "FAIL" for item in findings)


def format_finding(finding: Finding) -> str:
    target = f" [{finding.target}]" if finding.target else ""
    return f"{finding.level:<4} {finding.code}: {finding.message}{target}"
