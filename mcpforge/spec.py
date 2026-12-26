from __future__ import annotations

import copy
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .errors import SpecError

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MAX_SPEC_BYTES = 10 * 1024 * 1024


EXTERNAL_KEY = "x-mcpforge-external"
WARNINGS_KEY = "x-mcpforge-warnings"
NOT_FETCHED = "#/x-mcpforge-not-fetched/"  # marks a $ref to another website
MAX_EXTERNAL_DOCUMENTS = 5000  # the DigitalOcean spec is split over 2301 files


def load_spec(source: str, max_bytes: int = MAX_SPEC_BYTES) -> dict:
    """Load a spec from a file or http(s) URL. A spec split over several files
    (``$ref: ./paths/users.yaml#/get``) is bundled into one document."""
    budget = [max_bytes]
    document = _read_document(source, max_bytes, budget)
    return bundle_external_refs(document, source, max_bytes, budget)


def _read_document(source: str, max_bytes: int, budget: list[int]) -> dict:
    if max_bytes <= 0:
        raise SpecError("max spec size must be > 0")
    max_bytes = min(max_bytes, budget[0])
    if re.match(r"^https?://", source, re.I):
        request = urllib.request.Request(
            source,
            headers={
                "Accept": "application/json, application/yaml, text/yaml, */*",
                "User-Agent": f"mcpforge/{__version__}",  # some sites block a bare name
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        attempt = 0
        while True:
            try:
                with opener.open(request, timeout=30) as response:
                    raw = response.read(max_bytes + 1)
                    if len(raw) <= max_bytes and response.length:
                        raise http.client.IncompleteRead(raw, response.length)
                break
            except urllib.error.HTTPError as exc:
                # Rate limited (a split spec on GitHub can need hundreds of
                # fetches): wait as the server asks, at most twice.
                attempt += 1
                if exc.code not in (429, 503) or attempt >= 3:
                    raise SpecError(f"could not load spec from URL: {exc}") from exc
                time.sleep(_retry_after_seconds(exc.headers.get("Retry-After"), attempt))
            except Exception as exc:
                # A split spec can need hundreds of fetches; retry a dropped
                # connection twice before giving up.
                attempt += 1
                if attempt >= 3:
                    raise SpecError(f"could not load spec from URL: {exc}") from exc
                time.sleep(attempt)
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
    budget[0] -= len(raw)
    return parse_spec_text(text, source)


def _retry_after_seconds(value, attempt: int) -> float:
    """Seconds to wait before a retry: the Retry-After seconds if given
    (capped at 30), else 2 x attempt."""
    try:
        return min(max(float(value), 0.0), 30.0)
    except (TypeError, ValueError):
        return 2.0 * attempt


def _external_target(ref_path: str, base: str, root_source: str) -> str | None:
    """Where an external $ref points, checked against the root spec's location:
    for a URL spec, only the same origin; for a file spec, only files in the
    spec's own folder tree. None means another website, which is never fetched."""
    if _is_http_url(root_source):
        target = urllib.parse.urljoin(base, ref_path)
        root_parts = urllib.parse.urlsplit(root_source)
        parts = urllib.parse.urlsplit(target)
        if (parts.scheme.lower(), parts.netloc.lower()) != (
            root_parts.scheme.lower(),
            root_parts.netloc.lower(),
        ):
            return None
        return urllib.parse.urlunsplit(parts._replace(fragment=""))
    if _is_http_url(ref_path):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*:", ref_path, re.I) or ref_path.startswith(("/", "\\")):
        raise SpecError(
            f"external $ref {ref_path!r} must be a relative file path for a file spec"
        )
    root_dir = os.path.dirname(os.path.abspath(root_source))
    target = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(base)), urllib.parse.unquote(ref_path))
    )
    if os.path.commonpath([root_dir, target]) != root_dir:
        raise SpecError(f"external $ref {ref_path!r} points outside the spec's folder")
    return target


def bundle_external_refs(
    document: dict,
    source: str,
    max_bytes: int = MAX_SPEC_BYTES,
    budget: list[int] | None = None,
) -> dict:
    """Bring every external ``$ref`` into the document.

    Each referenced file is stored whole under ``x-mcpforge-external`` and
    every ref is rewritten to a local pointer into it, including the local
    ``#/...`` refs inside that file, which point at that file's own root.
    """
    if budget is None:
        budget = [max_bytes]
    documents: dict[str, tuple[str, dict]] = {}
    pending: list[tuple[str, dict, str | None]] = [(source, document, None)]

    def rewrite(node, base: str, prefix: str | None):
        if isinstance(node, dict):
            ref = node.get("$ref")
            out = {}
            for key, value in node.items():
                if key == "$ref" and isinstance(ref, str):
                    out[key] = rewrite_ref(ref, base, prefix)
                elif _is_literal(key, value):
                    # Literal values and vendor extensions are never resolved
                    # (as in check_refs), so a stray ref there is left alone.
                    out[key] = value
                elif key in REF_MAP_KEYS and isinstance(value, dict):
                    # Entries of a map are names ("default" response, "value"
                    # property), never literal keywords.
                    out[key] = {name: rewrite(item, base, prefix) for name, item in value.items()}
                else:
                    out[key] = rewrite(value, base, prefix)
            return out
        if isinstance(node, list):
            return [rewrite(value, base, prefix) for value in node]
        return node

    def rewrite_ref(ref: str, base: str, prefix: str | None) -> str:
        if ref.startswith("#"):
            return ref if prefix is None else prefix + ref[1:]
        ref_path, _, fragment = ref.partition("#")
        if not ref_path:
            return ref
        target = _external_target(ref_path, base, source)
        if target is None:
            return NOT_FETCHED + (urllib.parse.urljoin(base, ref) if _is_http_url(base) else ref)
        if target == os.path.abspath(source) or target == source:
            return "#" + fragment if fragment else "#"
        if target not in documents:
            if len(documents) >= MAX_EXTERNAL_DOCUMENTS:
                raise SpecError(
                    f"spec references more than {MAX_EXTERNAL_DOCUMENTS} external documents"
                )
            if budget[0] <= 0:
                raise SpecError(f"spec and its external $ref files exceed {max_bytes} bytes")
            loaded = _read_document(target, max_bytes, budget)
            key = f"#/{EXTERNAL_KEY}/d{len(documents)}"
            documents[target] = (key, loaded)
            pending.append((target, loaded, key))
        key = documents[target][0]
        return key + fragment if fragment else key

    def has_external(node) -> bool:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and not ref.startswith("#"):
                return True
            return any(
                any(has_external(item) for item in value.values())
                if key in REF_MAP_KEYS and isinstance(value, dict)
                else has_external(value)
                for key, value in node.items()
                if not _is_literal(key, value)
            )
        if isinstance(node, list):
            return any(has_external(value) for value in node)
        return False

    if not has_external(document):
        return document
    bundled: dict[str, dict] = {}
    root = None
    while pending:
        base, node, prefix = pending.pop(0)
        converted = rewrite(node, base, prefix)
        if prefix is None:
            root = converted
        else:
            bundled[prefix.rsplit("/", 1)[1]] = converted
    assert root is not None
    root = dict(root)
    root[EXTERNAL_KEY] = bundled
    return root


def _spec_yaml_loader(yaml):
    """SafeLoader that reads a bare ``=`` as the string "=".

    YAML 1.1 resolves a plain ``=`` to the ``value`` tag, which SafeLoader
    cannot construct; real specs (Zendesk's) use ``change: =`` in examples."""

    class SpecLoader(yaml.SafeLoader):
        pass

    SpecLoader.add_constructor("tag:yaml.org,2002:value", SpecLoader.construct_yaml_str)
    return SpecLoader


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
            data = yaml.load(text, Loader=_spec_yaml_loader(yaml))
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


def normalize_spec(
    document: dict, base_url: str | None = None, *, source: str | None = None
) -> tuple[dict, str]:
    """Normalize a spec. ``source`` is where it was loaded from; when it is an
    http(s) URL, relative server URLs (OpenAPI 3) and a missing ``host``
    (Swagger 2.0) resolve against it, as both specifications require."""
    if not isinstance(document, dict):
        raise SpecError("spec must be an object")
    version = document.get("openapi")
    if isinstance(version, str):
        if not version.startswith("3."):
            raise SpecError(f"unsupported OpenAPI version: {version}")
        spec = copy.deepcopy(document)
    elif str(document.get("swagger", "")) == "2.0":
        spec = _swagger_to_openapi(document)
        location = _document_location(document, source)
        if "servers" not in spec and _is_http_url(location):
            parts = urllib.parse.urlsplit(location)
            base_path = document.get("basePath") if isinstance(document.get("basePath"), str) else ""
            spec["servers"] = [{"url": f"{parts.scheme}://{parts.netloc}{base_path}"}]
    else:
        raise SpecError("spec must declare 'openapi: 3.x' or 'swagger: \"2.0\"'")
    if not isinstance(spec.get("paths", {}), dict):
        raise SpecError("'paths' must be an object")
    dangling = _relax_dangling_refs(spec)
    if dangling:
        spec[WARNINGS_KEY] = [
            f"$ref {ref[len(NOT_FETCHED):]!r} is on another website and was not fetched; "
            "that part of the spec is ignored. Bundle it into the spec to use it."
            if ref.startswith(NOT_FETCHED)
            else f"$ref {ref!r} points at nothing in the spec; that schema accepts any value."
            for ref in dangling
        ]
    check_refs(spec)
    resolved_base = resolve_base_url(spec, base_url, source=_document_location(document, source))
    return spec, resolved_base


def _document_location(document: dict, source: str | None) -> str | None:
    """Where relative URLs in the spec resolve from. A copy taken from an API
    directory (APIs.guru) records its real location in ``info.x-origin``;
    that location, not the mirror's, is what relative server URLs mean."""
    info = document.get("info") if isinstance(document.get("info"), dict) else {}
    origins = info.get("x-origin")
    if isinstance(origins, dict):
        origins = [origins]
    if isinstance(origins, list):
        for origin in origins:
            url = origin.get("url") if isinstance(origin, dict) else None
            if _is_http_url(url):
                return url
    return source


def _is_http_url(value: str | None) -> bool:
    return isinstance(value, str) and re.match(r"^https?://", value, re.I) is not None


def _shared_operation_servers(spec: dict):
    """Servers declared on every operation (path or operation level), if all agree."""
    paths = spec.get("paths") if isinstance(spec.get("paths"), dict) else {}
    shared = None
    for raw_item in paths.values():
        item = deref(spec, raw_item) if isinstance(raw_item, dict) else raw_item
        if not isinstance(item, dict):
            continue
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            servers = op.get("servers") or item.get("servers")
            if not isinstance(servers, list) or not servers or not isinstance(servers[0], dict):
                return None
            if shared is None:
                shared = servers
            elif servers[0].get("url") != shared[0].get("url"):
                return None
    return shared


def _any_operation_servers(spec: dict) -> bool:
    paths = spec.get("paths") if isinstance(spec.get("paths"), dict) else {}
    for raw_item in paths.values():
        item = deref(spec, raw_item) if isinstance(raw_item, dict) else raw_item
        if not isinstance(item, dict):
            continue
        if item.get("servers"):
            return True
        if any(isinstance(item.get(m), dict) and item[m].get("servers") for m in HTTP_METHODS):
            return True
    return False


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


def _is_literal(key, value) -> bool:
    """A key whose value is data, not schema: never searched for $refs
    (the same rule as check_refs)."""
    if key in LITERAL_KEYS or (isinstance(key, str) and key.startswith("x-")):
        return True
    return key == "examples" and isinstance(value, list)


def _relax_dangling_refs(spec: dict) -> list[str]:
    """Replace each local ``$ref`` whose target does not exist with an
    accept-anything schema, so one typo does not reject the whole spec.
    Returns the dangling refs, sorted."""
    dangling: set[str] = set()

    def fix(node):
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/"):
                try:
                    resolve_pointer(spec, ref)
                except SpecError:
                    dangling.add(ref)
                    return {}
            for key, value in list(node.items()):
                if _is_literal(key, value):
                    continue
                if key in REF_MAP_KEYS and isinstance(value, dict):
                    for name, item in list(value.items()):
                        value[name] = fix(item)
                    continue
                node[key] = fix(value)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                node[index] = fix(value)
        return node

    fix(spec)
    return sorted(dangling)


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


def resolve_base_url(spec: dict, override: str | None = None, *, source: str | None = None) -> str:
    if override:
        return override.strip().rstrip("/")
    servers = spec.get("servers")
    if not isinstance(servers, list) or not servers:
        servers = _shared_operation_servers(spec)
    if (not isinstance(servers, list) or not servers) and _is_http_url(source) and not _any_operation_servers(spec):
        # OpenAPI 3: with no servers at all, the default server URL is "/",
        # relative to where the spec was loaded from.
        servers = [{"url": "/"}]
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
            raise SpecError(
                f"server URL has variables without defaults: {url}; "
                "give the real one with --base-url"
            )
        if _is_http_url(source) and not urllib.parse.urlsplit(url).scheme:
            # An empty URL means the spec's folder, not the spec file itself.
            url = urllib.parse.urljoin(source, url or ".")
            return url.rstrip("/")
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
        if not isinstance(schemes, list) or not schemes:
            schemes = ["https"]
        # Swagger 2 lists the schemes the API serves; plain http is used only
        # when it is the only one.
        scheme = "https" if "https" in schemes else schemes[0]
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
