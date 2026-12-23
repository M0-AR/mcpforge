from __future__ import annotations

import copy
import json
import re
import urllib.parse
import urllib.request

from .errors import SpecError

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MAX_SPEC_BYTES = 10 * 1024 * 1024


def load_spec(source: str, max_bytes: int = MAX_SPEC_BYTES) -> dict:
    if max_bytes <= 0:
        raise SpecError("max spec size must be > 0")
    if re.match(r"^https?://", source, re.I):
        request = urllib.request.Request(
            source,
            headers={
                "Accept": "application/json, application/yaml, text/yaml, */*",
                "User-Agent": "mcpforge",
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=30) as response:
                raw = response.read(max_bytes + 1)
        except Exception as exc:
            raise SpecError(f"could not load spec from URL: {exc}") from exc
        if len(raw) > max_bytes:
            raise SpecError(f"spec exceeds {max_bytes} bytes")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SpecError(f"spec is not valid UTF-8: {exc}") from exc
    else:
        try:
            with open(source, "rb") as handle:
                raw = handle.read(max_bytes + 1)
        except OSError as exc:
            raise SpecError(f"could not read spec {source!r}: {exc}") from exc
        if len(raw) > max_bytes:
            raise SpecError(f"spec exceeds {max_bytes} bytes")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SpecError(f"spec is not valid UTF-8: {exc}") from exc
    return parse_spec_text(text, source)


def parse_spec_text(text: str, source: str = "<spec>") -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as json_error:
        try:
            import yaml
        except ImportError:
            raise SpecError(
                f"{source} is not JSON and PyYAML is not installed; "
                "install PyYAML or convert the spec to JSON"
            ) from json_error
        try:
            data = yaml.safe_load(text)
        except Exception as exc:
            raise SpecError(f"{source} is neither valid JSON nor valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise SpecError(f"{source} must contain a JSON/YAML object at the top level")
    return data


def resolve_pointer(root: dict, ref: str):
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise SpecError(f"unsupported $ref (only local '#/...' refs are allowed): {ref!r}")
    fragment = urllib.parse.unquote(ref[1:])
    target = root
    for raw_part in fragment.split("/")[1:]:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict) and part in target:
            target = target[part]
        elif isinstance(target, list) and part.isdigit() and int(part) < len(target):
            target = target[int(part)]
        else:
            raise SpecError(f"unresolvable $ref: {ref}")
    return target


def deref(root: dict, node):
    seen: set[str] = set()
    while isinstance(node, dict) and isinstance(node.get("$ref"), str):
        ref = node["$ref"]
        if ref in seen:
            raise SpecError(f"circular $ref chain: {ref}")
        seen.add(ref)
        node = resolve_pointer(root, ref)
    return node


def normalize_spec(document: dict, base_url: str | None = None) -> tuple[dict, str]:
    if not isinstance(document, dict):
        raise SpecError("spec must be an object")
    version = document.get("openapi")
    if isinstance(version, str):
        if not version.startswith("3."):
            raise SpecError(f"unsupported OpenAPI version: {version}")
        spec = copy.deepcopy(document)
    elif str(document.get("swagger", "")) == "2.0":
        spec = _swagger_to_openapi(document)
    else:
        raise SpecError("spec must declare 'openapi: 3.x' or 'swagger: \"2.0\"'")
    if not isinstance(spec.get("paths", {}), dict):
        raise SpecError("'paths' must be an object")
    check_refs(spec)
    resolved_base = resolve_base_url(spec, base_url)
    return spec, resolved_base


REF_MAP_KEYS = {
    "properties",
    "patternProperties",
    "dependentSchemas",
    "definitions",
    "$defs",
    "schemas",
    "responses",
    "headers",
    "callbacks",
    "links",
    "requestBodies",
    "securitySchemes",
    "parameters",
    "paths",
    "webhooks",
    "content",
    "encoding",
    "variables",
    "scopes",
    "mapping",
    "examples",
}
LITERAL_KEYS = {
    "example",
    "default",
    "enum",
    "const",
    "value",
    "dependentRequired",
    "security",
}


def check_refs(spec: dict) -> None:
    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"]
                if not isinstance(ref, str) or not ref.startswith("#/"):
                    raise SpecError(
                        f"external or non-local $ref is not supported: {ref!r}; "
                        "bundle the referenced schemas into the spec first"
                    )
                resolve_pointer(spec, ref)
            for key, value in node.items():
                if key in LITERAL_KEYS or key.startswith("x-"):
                    continue
                if key == "examples" and isinstance(value, list):
                    continue
                if key in REF_MAP_KEYS and isinstance(value, dict):
                    for item in value.values():
                        walk(item)
                    continue
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(spec)


def resolve_base_url(spec: dict, override: str | None = None) -> str:
    if override:
        return override.strip().rstrip("/")
    servers = spec.get("servers")
    if not isinstance(servers, list) or not servers:
        return ""
    for server in servers:
        if not isinstance(server, dict) or not isinstance(server.get("url"), str):
            continue
        url = server["url"]
        variables = server.get("variables") if isinstance(server.get("variables"), dict) else {}

        def replace(match: re.Match) -> str:
            name = match.group(1)
            variable = variables.get(name)
            if isinstance(variable, dict) and "default" in variable:
                return str(variable["default"])
            return match.group(0)

        url = re.sub(r"\{([^{}]+)\}", replace, url).strip()
        if "{" in url or "}" in url:
            raise SpecError(f"server URL has variables without defaults: {url}")
        return url.rstrip("/") if url != "/" else ""
    return ""


def _rewrite_refs(node, prefix_map: dict[str, str]):
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                for old, new in prefix_map.items():
                    if value.startswith(old):
                        value = new + value[len(old):]
                        break
                out[key] = value
            else:
                out[key] = _rewrite_refs(value, prefix_map)
        return out
    if isinstance(node, list):
        return [_rewrite_refs(value, prefix_map) for value in node]
    return node


SWAGGER_PARAM_SCHEMA_KEYS = (
    "type",
    "format",
    "items",
    "enum",
    "default",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "multipleOf",
)


def _swagger_schema(schema):
    if not isinstance(schema, dict):
        return {}
    out = _rewrite_refs(copy.deepcopy(schema), {"#/definitions/": "#/components/schemas/"})
    if out.get("type") == "file":
        out["type"] = "string"
        out.setdefault("format", "binary")
    if isinstance(out.get("items"), list):
        out["items"] = [_swagger_schema(item) for item in out["items"]]
    elif isinstance(out.get("items"), dict):
        out["items"] = _swagger_schema(out["items"])
    return out


def _swagger_param_schema(param: dict) -> dict:
    schema = {}
    for key in SWAGGER_PARAM_SCHEMA_KEYS:
        if key in param:
            schema[key] = copy.deepcopy(param[key])
    if schema.get("type") == "file":
        schema["type"] = "string"
        schema.setdefault("format", "binary")
    if isinstance(schema.get("items"), dict):
        schema["items"] = _swagger_param_schema(schema["items"])
    schema.setdefault("type", "string")
    if param.get("description") and "description" not in schema:
        schema["description"] = param["description"]
    return schema


def _swagger_collection_style(param: dict) -> tuple[str, bool]:
    fmt = str(param.get("collectionFormat") or "csv")
    if fmt == "multi":
        return "form", True
    if fmt == "ssv":
        return "spaceDelimited", False
    if fmt == "pipes":
        return "pipeDelimited", False
    location = param.get("in")
    if location == "path":
        return "simple", False
    if location == "header":
        return "simple", False
    return "form", False


def _convert_security_schemes(definitions: dict) -> dict:
    schemes = {}
    for name, raw in definitions.items():
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")
        if kind == "basic":
            schemes[name] = {"type": "http", "scheme": "basic"}
            if raw.get("description"):
                schemes[name]["description"] = raw["description"]
        elif kind == "apiKey":
            schemes[name] = {
                "type": "apiKey",
                "in": raw.get("in", "header"),
                "name": raw.get("name", "X-API-Key"),
            }
            if raw.get("description"):
                schemes[name]["description"] = raw["description"]
        elif kind == "oauth2":
            flow_name = raw.get("flow")
            flow_key = {
                "implicit": "implicit",
                "password": "password",
                "application": "clientCredentials",
                "accessCode": "authorizationCode",
            }.get(flow_name, "implicit")
            flow = {"scopes": copy.deepcopy(raw.get("scopes") or {})}
            if flow_name in ("implicit", "accessCode") and raw.get("authorizationUrl"):
                flow["authorizationUrl"] = raw["authorizationUrl"]
            if flow_name in ("password", "application", "accessCode") and raw.get("tokenUrl"):
                flow["tokenUrl"] = raw["tokenUrl"]
            schemes[name] = {"type": "oauth2", "flows": {flow_key: flow}}
            if raw.get("description"):
                schemes[name]["description"] = raw["description"]
        else:
            schemes[name] = copy.deepcopy(raw)
    return schemes


def _swagger_to_openapi(document: dict) -> dict:
    original = copy.deepcopy(document)
    out = {
        key: copy.deepcopy(value)
        for key, value in original.items()
        if key
        not in (
            "swagger",
            "host",
            "basePath",
            "schemes",
            "definitions",
            "parameters",
            "responses",
            "securityDefinitions",
            "consumes",
            "produces",
        )
    }
    out["openapi"] = "3.0.3"
    components = out.setdefault("components", {})
    definitions = original.get("definitions")
    if isinstance(definitions, dict) and definitions:
        components["schemas"] = {
            name: _swagger_schema(schema) for name, schema in definitions.items()
        }
    security_definitions = original.get("securityDefinitions")
    if isinstance(security_definitions, dict) and security_definitions:
        components["securitySchemes"] = _convert_security_schemes(security_definitions)
    host = original.get("host")
    if isinstance(host, str) and host:
        schemes = original.get("schemes") or ["https"]
        scheme = schemes[0] if isinstance(schemes, list) and schemes else "https"
        base_path = original.get("basePath") or ""
        out["servers"] = [{"url": f"{scheme}://{host}{base_path}"}]
    doc_consumes = original.get("consumes") if isinstance(original.get("consumes"), list) else []
    doc_produces = original.get("produces") if isinstance(original.get("produces"), list) else []
    paths_out: dict = {}
    for path, raw_item in (original.get("paths") or {}).items():
        if not isinstance(raw_item, dict):
            continue
        item_common = {k: copy.deepcopy(v) for k, v in raw_item.items() if k not in HTTP_METHODS and k != "parameters"}
        path_params_raw = raw_item.get("parameters") if isinstance(raw_item.get("parameters"), list) else []
        path_params_out = []
        for raw_param in path_params_raw:
            param = deref(original, raw_param)
            if not isinstance(param, dict):
                continue
            if param.get("in") == "body":
                continue
            if param.get("in") == "formData":
                continue
            path_params_out.append(_convert_swagger_param(original, param))
        if path_params_out:
            item_common["parameters"] = path_params_out
        for method in HTTP_METHODS:
            raw_op = raw_item.get(method)
            if not isinstance(raw_op, dict):
                continue
            raw_op = deref(original, raw_op) if "$ref" in raw_op else raw_op
            op = {
                k: copy.deepcopy(v)
                for k, v in raw_op.items()
                if k not in ("parameters", "requestBody", "responses")
            }
            consumes = raw_op.get("consumes") if isinstance(raw_op.get("consumes"), list) else doc_consumes
            produces = raw_op.get("produces") if isinstance(raw_op.get("produces"), list) else doc_produces
            params_out = []
            body_param = None
            form_params = []
            for raw_param in raw_op.get("parameters") or []:
                param = deref(original, raw_param)
                if not isinstance(param, dict):
                    continue
                location = param.get("in")
                if location == "body":
                    body_param = param
                elif location == "formData":
                    form_params.append(param)
                else:
                    params_out.append(_convert_swagger_param(original, param))
            if params_out:
                op["parameters"] = params_out
            if body_param is not None:
                media_types = [t for t in consumes if isinstance(t, str)] or ["application/json"]
                body_schema = _swagger_schema(body_param.get("schema") or {})
                request_body = {
                    "content": {media: {"schema": copy.deepcopy(body_schema)} for media in media_types}
                }
                if body_param.get("required"):
                    request_body["required"] = True
                if body_param.get("description"):
                    request_body["description"] = body_param["description"]
                op["requestBody"] = request_body
            elif form_params:
                properties = {}
                required = []
                has_file = False
                for param in form_params:
                    name = param.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    schema = _swagger_param_schema(param)
                    if schema.get("format") == "binary":
                        has_file = True
                    properties[name] = schema
                    if param.get("required"):
                        required.append(name)
                media_type = (
                    "multipart/form-data" if has_file else "application/x-www-form-urlencoded"
                )
                for candidate in consumes:
                    if candidate in ("multipart/form-data", "application/x-www-form-urlencoded"):
                        media_type = candidate
                        break
                form_schema = {"type": "object", "properties": properties}
                if required:
                    form_schema["required"] = required
                op["requestBody"] = {
                    "content": {media_type: {"schema": form_schema}},
                    "required": bool(required),
                }
            responses_out = {}
            raw_responses = raw_op.get("responses")
            if isinstance(raw_responses, dict):
                for status, raw_response in raw_responses.items():
                    response = deref(original, raw_response)
                    if not isinstance(response, dict):
                        continue
                    converted_response = {
                        "description": str(response.get("description") or "")
                    }
                    schema = response.get("schema")
                    if schema is not None:
                        media_types = [t for t in produces if isinstance(t, str)] or ["application/json"]
                        converted_response["content"] = {
                            media: {"schema": _swagger_schema(schema)} for media in media_types
                        }
                    if isinstance(response.get("headers"), dict):
                        headers_out = {}
                        for header_name, raw_header in response["headers"].items():
                            header = deref(original, raw_header)
                            if not isinstance(header, dict):
                                continue
                            header_out = {"schema": _swagger_param_schema(header)}
                            if header.get("description"):
                                header_out["description"] = header["description"]
                            headers_out[header_name] = header_out
                        if headers_out:
                            converted_response["headers"] = headers_out
                    responses_out[str(status)] = converted_response
            if not responses_out:
                responses_out["default"] = {"description": ""}
            op["responses"] = responses_out
            item_common[method] = op
        paths_out[path] = item_common
    out["paths"] = paths_out
    return out


def _convert_swagger_param(original: dict, param: dict) -> dict:
    location = param.get("in")
    name = param.get("name")
    if not isinstance(name, str) or not isinstance(location, str):
        raise SpecError("Swagger parameter must have string 'name' and 'in'")
    converted = {
        "name": name,
        "in": location,
        "required": bool(param.get("required")) or location == "path",
        "schema": _swagger_param_schema(param),
    }
    if param.get("description"):
        converted["description"] = param["description"]
    if location in ("query", "path", "header", "cookie"):
        style, explode = _swagger_collection_style(param)
        converted["style"] = style
        converted["explode"] = explode
    if location == "query" and "allowEmptyValue" in param:
        converted["allowEmptyValue"] = param["allowEmptyValue"]
    return converted
