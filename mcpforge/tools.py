from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from .errors import SpecError
from .schema import RefCollector
from .spec import HTTP_METHODS, WARNINGS_KEY, deref

READ_METHODS = {"get", "head", "options"}
IDEMPOTENT_METHODS = {"get", "head", "options", "put", "delete"}
MAX_TOOL_NAME = 64
MAX_DESCRIPTION = 2000
MAX_TITLE = 120
# An outputSchema larger than this is still enforced on every response but is
# not sent in tools/list: some specs (Stripe) expand to ~700 KB per tool, which
# no client or model context can use.
MAX_ADVERTISED_OUTPUT_SCHEMA = 64 * 1024
DEFAULT_INSTRUCTIONS_LIMIT = 512

_UNSAFE_CHARS = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
_PATH_PARAM = re.compile(r"\{([^{}]+)\}")
_HEADER_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")


@dataclass
class ParamSpec:
    name: str
    arg: str
    location: str
    required: bool
    schema: dict
    style: str
    explode: bool
    allow_reserved: bool = False


@dataclass
class ToolBinding:
    name: str
    title: str
    description: str
    method: str
    path: str
    base_url: str
    params: list[ParamSpec] = field(default_factory=list)
    body_arg: str | None = None
    body_kind: str | None = None
    body_content_type: str | None = None
    body_required: bool = False
    input_schema: dict = field(default_factory=dict)
    output_schema: dict | None = None
    annotations: dict = field(default_factory=dict)
    security: list[dict] | None = None
    advertise_output_schema: bool = True

    def to_mcp(self) -> dict:
        tool: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
        }
        if self.output_schema is not None and self.advertise_output_schema:
            tool["outputSchema"] = self.output_schema
        tool["annotations"] = dict(self.annotations)
        return tool


@dataclass
class ToolCatalog:
    name: str
    title: str
    version: str
    instructions: str
    base_url: str
    tools: list[ToolBinding]
    warnings: list[str] = field(default_factory=list)
    security_schemes: dict = field(default_factory=dict)

    def to_mcp_tools(self) -> list[dict]:
        return [tool.to_mcp() for tool in self.tools]

    def get(self, name: str) -> ToolBinding | None:
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None


def sanitize_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _UNSAFE_CHARS.sub("", text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        text = text[: max(0, limit - 3)].rstrip() + "..."
    return text


def _json_media(media_type: str) -> bool:
    base = media_type.split(";", 1)[0].strip().lower()
    return base in ("application/json", "text/json") or base.endswith("+json")


def _slug(value: str, fallback: str = "server") -> str:
    name = re.sub(r"[^A-Za-z0-9]+", "-", value or "").strip("-").lower()
    return name[:64] or fallback


def _operation_base_name(method: str, path: str, op: dict) -> str:
    raw_id = op.get("operationId")
    if isinstance(raw_id, str) and raw_id.strip():
        source = raw_id.strip()
    else:
        source = f"{method}_{path}"
    source = _PATH_PARAM.sub(lambda m: "by_" + m.group(1), source)
    source = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", source)
    source = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", source)
    name = re.sub(r"[^A-Za-z0-9]+", "_", source).strip("_").lower()
    name = re.sub(r"_+", "_", name)
    if not name:
        name = f"{method}_op"
    if not name[0].isalpha():
        name = f"op_{name}"
    if len(name) <= MAX_TOOL_NAME:
        return name
    digest = hashlib.sha1(source.encode("utf-8")).hexdigest()[:8]
    head = name[: MAX_TOOL_NAME - 9].rstrip("_")
    return f"{head}_{digest}"


def _unique_name(base: str, used: set[str]) -> str:
    if base not in used:
        used.add(base)
        return base
    counter = 2
    while True:
        suffix = f"_{counter}"
        candidate = base[: MAX_TOOL_NAME - len(suffix)].rstrip("_") + suffix
        if candidate not in used:
            used.add(candidate)
            return candidate
        counter += 1


def _unique_arg(base: str, used: set[str], location: str = "") -> str:
    if base not in used:
        used.add(base)
        return base
    candidate = f"{base}_{location}" if location else f"{base}_2"
    if candidate not in used:
        used.add(candidate)
        return candidate
    counter = 2
    while f"{base}_{counter}" in used:
        counter += 1
    candidate = f"{base}_{counter}"
    used.add(candidate)
    return candidate


def _compile_patterns(patterns, label: str) -> list[re.Pattern]:
    compiled = []
    for pattern in patterns or []:
        if not pattern:
            continue
        try:
            compiled.append(re.compile(pattern, re.I))
        except re.error as exc:
            raise SpecError(f"invalid {label} regex {pattern!r}: {exc}") from exc
    return compiled


def _matches(patterns: list[re.Pattern], candidates) -> bool:
    return any(p.search(c) for p in patterns for c in candidates if c)


def _select_body(spec: dict, op: dict) -> dict | None:
    raw_body = op.get("requestBody")
    if raw_body is None:
        return None
    body = deref(spec, raw_body)
    if not isinstance(body, dict):
        return None
    content = body.get("content")
    if not isinstance(content, dict) or not content:
        return None
    selection: tuple[str, str, Any] | None = None
    for media_type, media_obj in content.items():
        if isinstance(media_type, str) and _json_media(media_type) and isinstance(media_obj, dict):
            selection = (media_type, "json", media_obj)
            break
    if selection is None:
        for media_type, media_obj in content.items():
            if isinstance(media_type, str) and media_type.split(";", 1)[0].strip().lower() == "application/x-www-form-urlencoded" and isinstance(media_obj, dict):
                selection = (media_type, "form", media_obj)
                break
    if selection is None:
        for media_type, media_obj in content.items():
            if isinstance(media_type, str) and media_type.split(";", 1)[0].strip().lower() == "multipart/form-data" and isinstance(media_obj, dict):
                selection = (media_type, "multipart", media_obj)
                break
    if selection is None:
        for media_type, media_obj in content.items():
            if isinstance(media_type, str) and isinstance(media_obj, dict):
                selection = (media_type, "raw", media_obj)
                break
    if selection is None:
        return None
    media_type, kind, media_obj = selection
    schema = media_obj.get("schema")
    return {
        "media_type": media_type,
        "kind": kind,
        "schema": schema,
        "required": body.get("required") is True,
    }


def _inline_root_ref(schema: dict) -> dict:
    """Replace a ``$ref`` at the root of an output schema with its target.

    MCP clients require ``"type": "object"`` written at the root and reject
    the whole tools/list otherwise. ``$defs`` stays, so nested refs resolve."""
    defs = schema.get("$defs", {})
    seen = set()
    while isinstance(ref := schema.get("$ref"), str) and ref not in seen:
        seen.add(ref)
        target = defs.get(ref.removeprefix("#/$defs/"))
        if not isinstance(target, dict):
            break
        schema = {**target, **{k: v for k, v in schema.items() if k != "$ref"}}
    return schema


def _drop_client_only_checks(node):
    """Remove output-schema rules that client validators apply more strictly
    than mcpforge, so a client never refuses a reply mcpforge accepted:
    ``format`` (APIs send date-times without a time zone) and fractional
    ``multipleOf`` (float rounding fails 1.0695 against 0.00001)."""
    if isinstance(node, dict):
        return {
            key: _drop_client_only_checks(value)
            for key, value in node.items()
            if not (key == "format" and isinstance(value, str))
            and not (key == "multipleOf" and isinstance(value, float) and not value.is_integer())
        }
    if isinstance(node, list):
        return [_drop_client_only_checks(value) for value in node]
    return node


def _select_output_schema(spec: dict, op: dict) -> dict | None:
    responses = op.get("responses")
    if not isinstance(responses, dict):
        return None
    candidates: list[tuple[int, str, dict]] = []
    for key, raw_response in responses.items():
        key_str = str(key)
        priority = 99
        if re.fullmatch(r"2\d\d", key_str):
            status = int(key_str)
            if status == 204:
                continue
            priority = 0 if status in (200, 201, 202) else 1
        elif key_str.upper() == "2XX":
            status = 299
            priority = 2
        else:
            continue
        response = deref(spec, raw_response)
        if not isinstance(response, dict):
            continue
        content = response.get("content")
        if not isinstance(content, dict):
            continue
        selected_obj = None
        for media_type, media_obj in content.items():
            if isinstance(media_type, str) and _json_media(media_type) and isinstance(media_obj, dict):
                selected_obj = media_obj
                break
        if selected_obj is None or not isinstance(selected_obj.get("schema"), (dict, bool)):
            continue
        candidates.append((priority, key_str, selected_obj["schema"]))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


def _response_security(spec: dict, op: dict) -> tuple[list[dict] | None]:
    if "security" in op:
        raw = op.get("security")
        if isinstance(raw, list):
            return [entry for entry in raw if isinstance(entry, dict)]
        return []
    global_security = spec.get("security")
    if isinstance(global_security, list):
        return [entry for entry in global_security if isinstance(entry, dict)]
    return None


def _param_schema(spec: dict, raw_param: dict) -> dict:
    schema = raw_param.get("schema")
    if isinstance(schema, (dict, bool)):
        return schema if isinstance(schema, dict) else {}
    content = raw_param.get("content")
    if isinstance(content, dict):
        for media_type, media_obj in content.items():
            if _json_media(str(media_type)) and isinstance(media_obj, dict) and isinstance(media_obj.get("schema"), dict):
                return media_obj["schema"]
    fallback = {
        key: raw_param[key]
        for key in ("type", "format", "items", "enum", "minimum", "maximum", "default")
        if key in raw_param
    }
    fallback.setdefault("type", "string")
    return fallback


def _annotation_instructions(
    title: str, tool_count: int, override: str | None
) -> str:
    if override:
        return sanitize_text(override, 4000)
    text = (
        f"{title} exposes {tool_count} OpenAPI operation(s) as tools. "
        "Inspect tool schemas before calling. Read-only tools are marked with "
        "readOnlyHint; POST, PUT, PATCH and DELETE tools may change upstream state."
    )
    return sanitize_text(text, DEFAULT_INSTRUCTIONS_LIMIT)


def build_catalog(
    spec: dict,
    base_url: str | None = None,
    *,
    name: str | None = None,
    instructions: str | None = None,
    include=None,
    exclude=None,
    methods=None,
    tags=None,
    max_tools: int | None = None,
) -> ToolCatalog:
    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    api_title = sanitize_text(info.get("title") or name or "MCP server", 120)
    server_name = _slug(name or str(info.get("title") or ""), "mcpforge")
    version = str(info.get("version") or "0.0.0")
    resolved_base = (base_url or "").strip().rstrip("/")
    include_patterns = _compile_patterns(include, "include")
    exclude_patterns = _compile_patterns(exclude, "exclude")
    allowed_methods = (
        {str(m).strip().lower() for m in methods if str(m).strip()} if methods else None
    )
    for method in allowed_methods or set():
        if method not in HTTP_METHODS:
            raise SpecError(f"unsupported HTTP method in --methods: {method}")
    want_tags = {str(t) for t in (tags or []) if str(t)}
    spec_warnings = spec.get(WARNINGS_KEY)
    warnings: list[str] = [str(w) for w in spec_warnings] if isinstance(spec_warnings, list) else []
    selected = []
    paths = spec.get("paths") if isinstance(spec.get("paths"), dict) else {}
    for path, raw_item in paths.items():
        item = deref(spec, raw_item) if isinstance(raw_item, dict) else raw_item
        if not isinstance(item, dict):
            continue
        path_params = item.get("parameters") if isinstance(item.get("parameters"), list) else []
        for method in HTTP_METHODS:
            if allowed_methods is not None and method not in allowed_methods:
                continue
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            if want_tags:
                op_tags = {str(t) for t in (op.get("tags") or [])}
                if not (want_tags & op_tags):
                    continue
            base_name = _operation_base_name(method, path, op)
            candidates = (base_name, path, str(op.get("operationId") or ""))
            if include_patterns and not _matches(include_patterns, candidates):
                continue
            if exclude_patterns and _matches(exclude_patterns, candidates):
                continue
            selected.append((path, item, method, op, path_params, base_name))
    if max_tools is not None:
        if max_tools < 1:
            raise SpecError("--max-tools must be >= 1")
        if len(selected) > max_tools:
            warnings.append(
                f"Spec matched {len(selected)} operations; truncated to --max-tools {max_tools}."
            )
            selected = selected[:max_tools]
    tools: list[ToolBinding] = []
    used_names: set[str] = set()
    for path, item, method, op, path_params_raw, base_name in selected:
        tool_name = _unique_name(base_name, used_names)
        binding = _build_binding(
            spec,
            resolved_base,
            tool_name,
            method,
            path,
            op,
            path_params_raw,
            warnings,
        )
        tools.append(binding)
    hidden = [
        tool.name
        for tool in tools
        if tool.output_schema is not None
        and tool.output_schema.get("type") == "object"
        and not tool.advertise_output_schema
    ]
    if hidden:
        shown = ", ".join(hidden[:5]) + (f", ... (+{len(hidden) - 5} more)" if len(hidden) > 5 else "")
        warnings.append(
            f"{len(hidden)} tools have an outputSchema over {MAX_ADVERTISED_OUTPUT_SCHEMA // 1024} KiB; "
            f"it is enforced on responses but not sent in tools/list: {shown}"
        )
    catalog = ToolCatalog(
        name=server_name,
        title=api_title,
        version=version,
        instructions=_annotation_instructions(api_title, len(tools), instructions),
        base_url=resolved_base,
        tools=tools,
        warnings=warnings,
        security_schemes=(
            spec.get("components", {}).get("securitySchemes", {})
            if isinstance(spec.get("components"), dict)
            and isinstance(spec.get("components", {}).get("securitySchemes"), dict)
            else {}
        ),
    )
    return catalog


def _build_binding(
    spec: dict,
    base_url: str,
    tool_name: str,
    method: str,
    path: str,
    op: dict,
    path_params_raw: list,
    warnings: list[str],
) -> ToolBinding:
    collector = RefCollector(spec)
    properties: dict[str, Any] = {}
    required: list[str] = []
    params: list[ParamSpec] = []
    used_args: set[str] = set()
    merged: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    raw_parameters = list(path_params_raw) + list(op.get("parameters") or [])
    for raw in raw_parameters:
        param = deref(spec, raw)
        if not isinstance(param, dict):
            continue
        pname = param.get("name")
        location = param.get("in")
        if not isinstance(pname, str) or not isinstance(location, str):
            continue
        if location not in ("path", "query", "header", "cookie"):
            continue
        if not pname.strip() or (
            location == "header" and not _HEADER_TOKEN.fullmatch(pname)
        ):
            warnings.append(
                f"{tool_name}: {location} parameter {pname!r} has an empty or invalid name; skipped."
            )
            continue
        key = (location, pname)
        if key not in merged:
            order.append(key)
        merged[key] = param
    declared_path_params: set[str] = set()
    for location, pname in order:
        param = merged[(location, pname)]
        schema = collector.convert(_param_schema(spec, param))
        if not isinstance(schema, dict):
            schema = {}
        if param.get("description") and not schema.get("description"):
            schema["description"] = sanitize_text(param.get("description"), 500)
        arg = _unique_arg(pname, used_args, location)
        if arg != pname:
            warnings.append(
                f"{tool_name}: parameter {pname!r} ({location}) exposed as {arg!r} to avoid a name clash."
            )
        style = param.get("style")
        if not isinstance(style, str) or not style:
            style = "simple" if location in ("path", "header") else "form"
        explode = param.get("explode")
        if not isinstance(explode, bool):
            explode = style == "form"
        is_required = location == "path" or param.get("required") is True
        if location == "path":
            declared_path_params.add(pname)
        properties[arg] = schema
        if is_required:
            required.append(arg)
        params.append(
            ParamSpec(
                name=pname,
                arg=arg,
                location=location,
                required=is_required,
                schema=schema,
                style=style,
                explode=explode,
                allow_reserved=param.get("allowReserved") is True,
            )
        )
    for placeholder in _PATH_PARAM.findall(path):
        if placeholder in declared_path_params:
            continue
        declared_path_params.add(placeholder)
        warnings.append(
            f"{tool_name}: path placeholder {{{placeholder}}} is not declared as a parameter; assuming a required string."
        )
        arg = _unique_arg(placeholder, used_args, "path")
        schema = {"type": "string"}
        properties[arg] = schema
        required.append(arg)
        params.append(
            ParamSpec(
                name=placeholder,
                arg=arg,
                location="path",
                required=True,
                schema=schema,
                style="simple",
                explode=False,
            )
        )
    body = _select_body(spec, op)
    body_arg = None
    body_kind = None
    body_content_type = None
    body_required = False
    if body is not None:
        body_arg = _unique_arg("body", used_args)
        body_kind = body["kind"]
        body_content_type = body["media_type"]
        body_required = body["required"]
        body_schema_raw = body["schema"]
        body_schema = collector.convert(body_schema_raw) if isinstance(body_schema_raw, (dict, bool)) else {}
        properties[body_arg] = body_schema
        if body_required:
            required.append(body_arg)
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        input_schema["required"] = sorted(set(required))
    if collector.defs:
        input_schema["$defs"] = collector.defs
    output_schema = None
    raw_output = _select_output_schema(spec, op)
    if raw_output is not None:
        output_collector = RefCollector(spec)
        converted_output = output_collector.convert(raw_output)
        if isinstance(converted_output, dict) and converted_output:
            if output_collector.defs:
                converted_output = dict(converted_output)
                converted_output["$defs"] = output_collector.defs
            output_schema = _drop_client_only_checks(_inline_root_ref(converted_output))
        elif converted_output is True:
            output_schema = {}
    summary = op.get("summary") if isinstance(op.get("summary"), str) else ""
    description_text = op.get("description") if isinstance(op.get("description"), str) else ""
    parts = []
    if summary.strip():
        parts.append(summary.strip())
    if description_text.strip() and description_text.strip() != summary.strip():
        parts.append(description_text.strip())
    if not parts:
        parts.append(f"{method.upper()} {path}")
    description = sanitize_text("\n\n".join(parts), MAX_DESCRIPTION)
    title = sanitize_text(summary or op.get("operationId") or tool_name, MAX_TITLE) or tool_name
    read_only = method in READ_METHODS
    annotations = {
        "title": title,
        "readOnlyHint": read_only,
        "destructiveHint": not read_only,
        "idempotentHint": method in IDEMPOTENT_METHODS,
        "openWorldHint": True,
    }
    security = _response_security(spec, op)
    # MCP allows only object schemas here; others are enforced, not advertised.
    advertise_output = output_schema is None or (
        output_schema.get("type") == "object"
        and len(json.dumps(output_schema, ensure_ascii=False, separators=(",", ":")))
        <= MAX_ADVERTISED_OUTPUT_SCHEMA
    )
    return ToolBinding(
        name=tool_name,
        title=title,
        description=description,
        method=method.upper(),
        path=path,
        base_url=base_url,
        params=params,
        body_arg=body_arg,
        body_kind=body_kind,
        body_content_type=body_content_type,
        body_required=body_required,
        input_schema=input_schema,
        output_schema=output_schema,
        annotations=annotations,
        security=security,
        advertise_output_schema=advertise_output,
    )
