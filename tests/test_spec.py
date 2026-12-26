import builtins
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mcpforge.errors import SpecError
from mcpforge.spec import (
    check_refs,
    deref,
    load_spec,
    normalize_spec,
    parse_spec_text,
    resolve_base_url,
    resolve_pointer,
)


def minimal_openapi():
    return {
        "openapi": "3.0.3",
        "info": {"title": "Demo", "version": "1.0.0"},
        "servers": [{"url": "https://api.example.com/v1"}],
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }


def test_parse_json_and_yaml():
    spec = minimal_openapi()
    assert parse_spec_text(json.dumps(spec))["info"]["title"] == "Demo"
    yaml = pytest.importorskip("yaml")
    assert yaml is not None
    text = "openapi: 3.0.3\ninfo:\n  title: Y\n  version: '1'\npaths: {}\n"
    assert parse_spec_text(text)["info"]["title"] == "Y"


def test_parse_yaml_bare_equals_sign():
    # YAML 1.1 reads a plain "=" as the "value" tag; Zendesk's spec has it.
    pytest.importorskip("yaml")
    text = "openapi: 3.0.3\ninfo:\n  title: Z\n  version: '1'\npaths: {}\nx-example:\n  - change: =\n"
    assert parse_spec_text(text)["x-example"] == [{"change": "="}]


def test_parse_errors():
    with pytest.raises(SpecError):
        parse_spec_text("[]")
    with pytest.raises(SpecError):
        parse_spec_text("not: [valid: yaml")


def test_load_spec_missing_file(tmp_path):
    with pytest.raises(SpecError):
        load_spec(str(tmp_path / "missing.json"))


def test_load_spec_json_file(tmp_path):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(minimal_openapi()), encoding="utf-8")
    assert load_spec(str(path))["openapi"] == "3.0.3"


def test_load_spec_utf8_bom(tmp_path):
    path = tmp_path / "spec.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(minimal_openapi()).encode("utf-8"))
    assert load_spec(str(path))["info"]["title"] == "Demo"


def test_load_spec_custom_max_bytes(tmp_path):
    path = tmp_path / "spec.json"
    text = json.dumps(minimal_openapi())
    path.write_text(text, encoding="utf-8")
    size = len(text.encode("utf-8"))
    assert load_spec(str(path), max_bytes=size)["openapi"] == "3.0.3"
    with pytest.raises(SpecError) as excinfo:
        load_spec(str(path), max_bytes=size - 1)
    assert f"spec exceeds {size - 1} bytes" in str(excinfo.value)
    with pytest.raises(SpecError):
        load_spec(str(path), max_bytes=0)


def test_normalize_versions():
    spec, base = normalize_spec(minimal_openapi())
    assert base == "https://api.example.com/v1"
    assert spec["paths"]["/items"]["get"]["operationId"] == "listItems"

    v31 = minimal_openapi()
    v31["openapi"] = "3.1.0"
    assert normalize_spec(v31)[0]["openapi"] == "3.1.0"


def test_normalize_rejects_invalid_documents():
    with pytest.raises(SpecError):
        normalize_spec({"openapi": "2.0.0", "paths": {}})
    with pytest.raises(SpecError):
        normalize_spec({"swagger": "1.2", "paths": {}})
    with pytest.raises(SpecError):
        normalize_spec({"openapi": "3.0.3", "paths": []})
    with pytest.raises(SpecError):
        normalize_spec("not a dict")


def test_resolve_pointer_escapes_and_arrays():
    doc = {
        "components": {"schemas": {"A/B": {"type": "string"}, "C~D": {"type": "number"}}},
        "list": [{"type": "boolean"}],
    }
    assert resolve_pointer(doc, "#/components/schemas/A~1B") == {"type": "string"}
    assert resolve_pointer(doc, "#/components/schemas/C~0D") == {"type": "number"}
    assert resolve_pointer(doc, "#/list/0") == {"type": "boolean"}
    assert resolve_pointer(doc, "#/components/schemas/%41~1B") == {"type": "string"}
    with pytest.raises(SpecError):
        resolve_pointer(doc, "#/components/schemas/A%2FB")
    with pytest.raises(SpecError):
        resolve_pointer(doc, "#/list/9")
    with pytest.raises(SpecError):
        resolve_pointer(doc, "#/missing")
    with pytest.raises(SpecError):
        resolve_pointer(doc, "http://example.com/schema.json")


def test_deref_chain_and_cycle():
    doc = {"a": {"$ref": "#/b"}, "b": {"$ref": "#/c"}, "c": {"type": "string"}}
    assert deref(doc, {"$ref": "#/a"}) == {"type": "string"}
    cycle = {"a": {"$ref": "#/b"}, "b": {"$ref": "#/a"}}
    with pytest.raises(SpecError):
        deref(cycle, {"$ref": "#/a"})


def test_check_refs_rejects_external_and_missing():
    doc = {"openapi": "3.0.3", "paths": {"/x": {"get": {"responses": {"200": {"$ref": "other.json#/r"}}}}}}
    with pytest.raises(SpecError):
        check_refs(doc)
    doc["paths"]["/x"]["get"]["responses"]["200"]["$ref"] = "#/missing"
    with pytest.raises(SpecError):
        check_refs(doc)


def test_normalize_relaxes_a_dangling_local_ref_and_warns():
    # NASA TechPort's spec has one typo'd $ref; the other 101 tools must still work.
    from mcpforge.tools import build_catalog

    doc = minimal_openapi()
    doc["paths"]["/items"]["get"]["responses"]["200"]["content"] = {
        "application/json": {
            "schema": {"type": "object", "properties": {"e": {"$ref": "#/components/schemas/enum"}}}
        }
    }
    doc["paths"]["/other"] = {"get": {"operationId": "other", "responses": {"200": {"description": "ok"}}}}
    doc["components"] = {"schemas": {"enums": {"type": "string"}}}
    spec, _ = normalize_spec(doc)
    props = spec["paths"]["/items"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
    assert props["e"] == {}
    catalog = build_catalog(spec, "https://api.example.com/v1")
    assert [t.name for t in catalog.tools] == ["list_items", "other"]
    assert any("#/components/schemas/enum" in w for w in catalog.warnings)
    with pytest.raises(SpecError):
        normalize_spec({**minimal_openapi(), "x": {"$ref": "other.json#/r"}, "paths": {"/a": {"$ref": "other.json#/p"}}})


def test_check_refs_ignores_ref_named_properties_and_literals():
    doc = {
        "openapi": "3.0.3",
        "paths": {
            "/x": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/SchemaProps"},
                                "example": {"$ref": "literal-not-a-ref"},
                            }
                        }
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
        "components": {
            "schemas": {
                "SchemaProps": {
                    "type": "object",
                    "properties": {
                        "$ref": {"type": "string"},
                        "child": {"$ref": "#/components/schemas/SchemaProps"},
                    },
                    "dependentRequired": {"$ref": ["type"]},
                    "example": {"$ref": "literal-not-a-ref"},
                }
            }
        },
    }
    check_refs(doc)
    doc["components"]["schemas"]["SchemaProps"]["properties"]["bad"] = {
        "$ref": "https://example.com/schema.json"
    }
    with pytest.raises(SpecError):
        check_refs(doc)


def test_resolve_base_url_override_and_variables():
    spec = {
        "servers": [
            {
                "url": "https://{env}.example.com/{version}",
                "variables": {"env": {"default": "api"}, "version": {"default": "v2"}},
            }
        ]
    }
    assert resolve_base_url(spec) == "https://api.example.com/v2"
    assert resolve_base_url(spec, "https://override.example/") == "https://override.example"
    assert resolve_base_url({}) == ""
    assert resolve_base_url({"servers": []}) == ""
    with pytest.raises(SpecError):
        resolve_base_url({"servers": [{"url": "https://{env}.example.com"}]})


def swagger_document():
    return {
        "swagger": "2.0",
        "info": {"title": "Legacy", "version": "1.0"},
        "host": "legacy.example.com",
        "basePath": "/api",
        "schemes": ["https"],
        "consumes": ["application/json"],
        "produces": ["application/json"],
        "securityDefinitions": {
            "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
            "Basic": {"type": "basic"},
            "OAuth": {
                "type": "oauth2",
                "flow": "application",
                "tokenUrl": "https://legacy.example.com/token",
                "scopes": {"read": "Read"},
            },
            "Custom": {"type": "apiKey", "in": "query", "name": "k", "description": "custom"},
        },
        "definitions": {
            "Widget": {
                "type": "object",
                "required": ["name"],
                "properties": {"id": {"type": "string"}, "name": {"type": "string"}},
            }
        },
        "paths": {
            "/widgets/{id}": {
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "type": "string"},
                ],
                "get": {
                    "operationId": "getWidget",
                    "parameters": [
                        {
                            "name": "tags",
                            "in": "query",
                            "type": "array",
                            "items": {"type": "string"},
                            "collectionFormat": "multi",
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "ok",
                            "schema": {"$ref": "#/definitions/Widget"},
                            "headers": {"X-Rate": {"type": "integer"}},
                        }
                    },
                },
                "post": {
                    "operationId": "updateWidget",
                    "parameters": [
                        {"name": "body", "in": "body", "required": True, "schema": {"$ref": "#/definitions/Widget"}}
                    ],
                    "responses": {"200": {"description": "ok", "schema": {"$ref": "#/definitions/Widget"}}},
                },
            },
            "/upload": {
                "post": {
                    "operationId": "upload",
                    "parameters": [
                        {"name": "file", "in": "formData", "required": True, "type": "file"},
                        {"name": "note", "in": "formData", "type": "string"},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/form": {
                "post": {
                    "operationId": "form",
                    "consumes": ["application/x-www-form-urlencoded"],
                    "parameters": [
                        {"name": "name", "in": "formData", "required": True, "type": "string"},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }


def test_swagger_conversion():
    spec, base = normalize_spec(swagger_document())
    assert spec["openapi"] == "3.0.3"
    assert base == "https://legacy.example.com/api"
    assert "definitions" not in spec
    schemas = spec["components"]["schemas"]
    assert schemas["Widget"]["required"] == ["name"]
    schemes = spec["components"]["securitySchemes"]
    assert schemes["ApiKey"] == {"type": "apiKey", "in": "header", "name": "X-API-Key"}
    assert schemes["Basic"]["type"] == "http"
    assert schemes["Basic"]["scheme"] == "basic"
    assert "clientCredentials" in schemes["OAuth"]["flows"]
    assert schemes["OAuth"]["flows"]["clientCredentials"]["tokenUrl"].endswith("/token")
    assert schemes["Custom"]["description"] == "custom"

    get_op = spec["paths"]["/widgets/{id}"]["get"]
    assert get_op["parameters"][0]["name"] == "tags"
    assert get_op["parameters"][0]["style"] == "form"
    assert get_op["parameters"][0]["explode"] is True
    assert get_op["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Widget"
    }
    assert get_op["responses"]["200"]["headers"]["X-Rate"]["schema"]["type"] == "integer"

    post_op = spec["paths"]["/widgets/{id}"]["post"]
    body = post_op["requestBody"]
    assert body["required"] is True
    assert body["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Widget"}

    upload = spec["paths"]["/upload"]["post"]["requestBody"]["content"]
    assert "multipart/form-data" in upload
    upload_schema = upload["multipart/form-data"]["schema"]
    assert upload_schema["properties"]["file"] == {"type": "string", "format": "binary"}
    assert upload_schema["required"] == ["file"]

    form = spec["paths"]["/form"]["post"]["requestBody"]["content"]
    assert "application/x-www-form-urlencoded" in form
    assert form["application/x-www-form-urlencoded"]["schema"]["required"] == ["name"]


def test_swagger_security_flows_and_refs():
    doc = swagger_document()
    del doc["schemes"]
    spec, base = normalize_spec(doc)
    assert base.startswith("https://legacy.example.com/api")
    doc = swagger_document()
    doc["securityDefinitions"] = {
        "OAuth": {
            "type": "oauth2",
            "flow": "accessCode",
            "authorizationUrl": "https://auth.example.com/a",
            "tokenUrl": "https://auth.example.com/t",
            "scopes": {},
        }
    }
    spec, _ = normalize_spec(doc)
    flow = spec["components"]["securitySchemes"]["OAuth"]["flows"]["authorizationCode"]
    assert flow["authorizationUrl"] == "https://auth.example.com/a"
    assert flow["tokenUrl"] == "https://auth.example.com/t"


def test_swagger_prefers_https_when_both_schemes_are_listed():
    # The NYT Article Search spec lists ["http", "https"]; plain http is refused
    # by default, so http must be chosen only when it is the only scheme.
    doc = swagger_document()
    doc["schemes"] = ["http", "https"]
    assert normalize_spec(doc)[1] == "https://legacy.example.com/api"
    doc["schemes"] = ["http"]
    assert normalize_spec(doc)[1] == "http://legacy.example.com/api"
    doc["schemes"] = "https"
    assert normalize_spec(doc)[1] == "https://legacy.example.com/api"


def test_swagger_without_host_has_no_base():
    doc = swagger_document()
    del doc["host"]
    spec, base = normalize_spec(doc)
    assert base == ""
    assert "servers" not in spec


def test_swagger_without_host_uses_host_serving_the_spec():
    # Swagger 2.0: "If the host is not included, the host serving the documentation is to be used."
    doc = swagger_document()
    del doc["host"]
    spec, base = normalize_spec(doc, source="https://docs.example.com/swagger.json")
    assert base == "https://docs.example.com/api"
    del doc["basePath"]
    _, base = normalize_spec(doc, source="https://docs.example.com/swagger.json")
    assert base == "https://docs.example.com"


def test_relative_server_url_resolves_against_spec_url():
    # OpenAPI 3: server URLs may be relative to where the document is served.
    doc = minimal_openapi()
    doc["servers"] = [{"url": "/api/v3"}]
    _, base = normalize_spec(doc, source="https://pets.example.com/api/v3/openapi.json")
    assert base == "https://pets.example.com/api/v3"
    doc["servers"] = [{"url": "v2"}]
    _, base = normalize_spec(doc, source="https://pets.example.com/specs/openapi.json")
    assert base == "https://pets.example.com/specs/v2"
    # A local file has no location to resolve against: keep the old behaviour.
    doc["servers"] = [{"url": "/api/v3"}]
    _, base = normalize_spec(doc, source="/tmp/openapi.json")
    assert base == "/api/v3"
    # An absolute server URL is never rewritten.
    doc["servers"] = [{"url": "https://api.example.com/v1"}]
    _, base = normalize_spec(doc, source="https://other.example.com/openapi.json")
    assert base == "https://api.example.com/v1"


def test_path_level_servers_used_when_spec_has_no_top_level_servers():
    doc = minimal_openapi()
    del doc["servers"]
    doc["paths"]["/items"]["servers"] = [{"url": "https://api.example.com"}, {"url": "https://backup.example.com"}]
    doc["paths"]["/other"] = {
        "get": {
            "servers": [{"url": "https://api.example.com"}],
            "responses": {"200": {"description": "ok"}},
        }
    }
    assert resolve_base_url(doc) == "https://api.example.com"
    # Operations that disagree, or one without servers, leave the base unset as before.
    doc["paths"]["/other"]["get"]["servers"] = [{"url": "https://elsewhere.example.com"}]
    assert resolve_base_url(doc) == ""
    del doc["paths"]["/other"]["get"]["servers"]
    assert resolve_base_url(doc) == ""
    # Top-level servers still win.
    doc["servers"] = [{"url": "https://top.example.com"}]
    assert resolve_base_url(doc) == "https://top.example.com"


def test_swagger_builds_catalog():
    from mcpforge.tools import build_catalog

    spec, base = normalize_spec(swagger_document())
    catalog = build_catalog(spec, base)
    names = {tool.name for tool in catalog.tools}
    assert names == {"get_widget", "update_widget", "upload", "form"}
    get_tool = catalog.get("get_widget")
    assert [param.arg for param in get_tool.params] == ["id", "tags"]
    assert get_tool.params[1].explode is True
    assert get_tool.output_schema["type"] == "object"
    assert "Widget" in get_tool.output_schema["$defs"]


def test_load_spec_from_http_limits_and_utf8(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            routes = {
                "/spec": (200, json.dumps(minimal_openapi()).encode("utf-8")),
                "/large": (200, b"x" * 50),
                "/bad": (200, b"\xff\xfe\x00"),
            }
            status, body = routes.get(self.path, (404, b"{}"))
            if self.headers["User-Agent"] == "mcpforge":
                status = 403  # AlphaFold DB blocks a client name without a version
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        assert load_spec(base + "/spec")["openapi"] == "3.0.3"
        with pytest.raises(SpecError, match="spec exceeds 10 bytes"):
            load_spec(base + "/large", max_bytes=10)
        with pytest.raises(SpecError, match="not valid UTF-8"):
            load_spec(base + "/bad")
        with pytest.raises(SpecError, match="could not load spec from URL"):
            load_spec(base + "/missing")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    invalid = tmp_path / "bad.json"
    invalid.write_bytes(b"\xff\xfe")
    with pytest.raises(SpecError, match="not valid UTF-8"):
        load_spec(str(invalid))


def test_load_spec_from_url_retries_after_429(monkeypatch):
    hits = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            hits["n"] += 1
            if self.path == "/limited" and hits["n"] == 1:
                status, body = 429, b"slow down"
            elif self.path == "/limited":
                status, body = 200, json.dumps(minimal_openapi()).encode()
            else:
                status, body = 429, b"slow down"
            self.send_response(status)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert load_spec(base + "/limited")["openapi"] == "3.0.3"
        assert hits["n"] == 2
        hits["n"] = 0
        with pytest.raises(SpecError, match="429"):
            load_spec(base + "/always")
        assert hits["n"] == 3
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_server_variable_without_default_names_base_url():
    # Auth0's spec: https://{TENANT}.auth0.com/api/v2 with no default tenant.
    doc = {**minimal_openapi(), "servers": [{"url": "https://{TENANT}.auth0.com/api/v2"}]}
    with pytest.raises(SpecError, match="--base-url"):
        normalize_spec(doc)
    assert normalize_spec(doc, "https://samples.auth0.com/api/v2")[1] == "https://samples.auth0.com/api/v2"


def test_retry_after_seconds():
    from mcpforge.spec import _retry_after_seconds

    assert _retry_after_seconds("5", 1) == 5.0
    assert _retry_after_seconds("999", 1) == 30.0
    assert _retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT", 2) == 4.0
    assert _retry_after_seconds(None, 1) == 2.0


def test_parse_yaml_without_dependency(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "yaml":
            raise ImportError("blocked")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(SpecError, match="PyYAML is not installed"):
        parse_spec_text("openapi: 3.0.3\n")


def test_check_refs_examples_and_resolve_base_url_edges():
    check_refs({"examples": [{"$ref": "#/not/resolved"}]})
    with pytest.raises(SpecError):
        check_refs({"examples": {"bad": {"$ref": "#/missing"}}})

    assert resolve_base_url(
        {"servers": [None, {"url": 7}, {"url": "https://ok.example/"}]}
    ) == "https://ok.example"
    assert resolve_base_url({"servers": [None, {"url": 7}]}) == ""
    assert resolve_base_url({"servers": "not-a-list"}) == ""


def test_swagger_conversion_edge_cases():
    doc = {
        "swagger": "2.0",
        "info": {"title": "Edges", "version": "1"},
        "securityDefinitions": {
            "Broken": "not-an-object",
            "BasicDesc": {"type": "basic", "description": "basic auth"},
            "OAuthMissingToken": {"type": "oauth2", "flow": "password", "scopes": {}},
            "OAuthDesc": {
                "type": "oauth2",
                "flow": "implicit",
                "description": "implicit auth",
                "scopes": {"read": "Read"},
            },
            "Custom": {"type": "mutualTLS", "description": "custom scheme"},
        },
        "definitions": {
            "Odd": None,
            "File": {"type": "file"},
            "Tuple": {"type": "array", "items": [{"type": "string"}, {"type": "integer"}]},
            "Nested": {"type": "array", "items": {"type": "integer"}},
        },
        "paths": {
            "not-an-item": "ignored",
            "/items": {
                "parameters": [
                    None,
                    {"name": "ignored_body", "in": "body", "schema": {}},
                    {"name": "ignored_form", "in": "formData", "type": "string"},
                ],
                "post": {
                    "parameters": [
                        None,
                        {
                            "name": "space",
                            "in": "query",
                            "type": "array",
                            "items": {"type": "string"},
                            "collectionFormat": "ssv",
                            "description": "space list",
                        },
                        {
                            "name": "pipe",
                            "in": "path",
                            "type": "array",
                            "collectionFormat": "pipes",
                        },
                        {
                            "name": "head",
                            "in": "header",
                            "type": "array",
                            "collectionFormat": "csv",
                        },
                        {"name": "cook", "in": "cookie", "type": "string"},
                        {"name": "weird", "in": "weird", "type": "string"},
                        {
                            "name": "empty",
                            "in": "query",
                            "type": "string",
                            "allowEmptyValue": True,
                        },
                        {
                            "name": "payload",
                            "in": "body",
                            "description": "optional payload",
                            "schema": {"type": "object"},
                        },
                    ],
                    "responses": {
                        "200": None,
                        "201": {
                            "description": "ok",
                            "headers": {
                                "X-Bad": None,
                                "X-Rate": {"type": "string", "description": "rate"},
                            },
                        },
                        "202": {
                            "description": "nothing",
                            "headers": {"X-Bad": None},
                        },
                    },
                },
                "put": {
                    "parameters": [
                        {"in": "formData", "type": "string"},
                        {"name": "opt", "in": "formData", "type": "string"},
                    ],
                    "consumes": ["application/json", "multipart/form-data"],
                    "responses": [],
                },
            },
        },
    }
    spec, base = normalize_spec(doc)
    assert base == ""
    assert "not-an-item" not in spec["paths"]

    schemas = spec["components"]["schemas"]
    assert schemas["Odd"] == {}
    assert schemas["File"] == {"type": "string", "format": "binary"}
    assert schemas["Tuple"]["items"] == [{"type": "string"}, {"type": "integer"}]
    assert schemas["Nested"]["items"] == {"type": "integer"}

    schemes = spec["components"]["securitySchemes"]
    assert "Broken" not in schemes
    assert schemes["BasicDesc"]["description"] == "basic auth"
    assert "tokenUrl" not in schemes["OAuthMissingToken"]["flows"]["password"]
    assert schemes["OAuthDesc"]["description"] == "implicit auth"
    assert schemes["Custom"] == {"type": "mutualTLS", "description": "custom scheme"}

    post = spec["paths"]["/items"]["post"]
    params = {param["name"]: param for param in post["parameters"]}
    assert params["space"]["style"] == "spaceDelimited"
    assert params["space"]["explode"] is False
    assert params["space"]["description"] == "space list"
    assert params["pipe"]["style"] == "pipeDelimited"
    assert params["head"]["style"] == "simple"
    assert params["cook"]["style"] == "form"
    assert "style" not in params["weird"]
    assert params["empty"]["allowEmptyValue"] is True
    assert "payload" not in params
    assert post["requestBody"]["description"] == "optional payload"
    assert "required" not in post["requestBody"]

    responses = post["responses"]
    assert "200" not in responses
    assert "X-Bad" not in responses["201"]["headers"]
    assert responses["201"]["headers"]["X-Rate"]["description"] == "rate"
    assert "headers" not in responses["202"]

    put = spec["paths"]["/items"]["put"]
    form_body = put["requestBody"]
    assert "multipart/form-data" in form_body["content"]
    assert form_body["required"] is False
    assert form_body["content"]["multipart/form-data"]["schema"] == {
        "type": "object",
        "properties": {"opt": {"type": "string"}},
    }
    assert put["responses"] == {"default": {"description": ""}}


@pytest.mark.parametrize(
    "parameter",
    [
        {"in": "query", "type": "string"},
        {"name": "x", "type": "string"},
    ],
)
def test_swagger_parameter_requires_name_and_location(parameter):
    doc = {
        "swagger": "2.0",
        "info": {"title": "Bad param", "version": "1"},
        "paths": {
            "/x": {
                "get": {
                    "parameters": [parameter],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    with pytest.raises(SpecError, match="string 'name' and 'in'"):
        normalize_spec(doc)


def _write_yaml(path, data):
    import json as _json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(data), encoding="utf-8")


def test_split_spec_files_are_bundled(tmp_path):
    # Like the Lichess spec: path items and schemas live in their own files,
    # and those files use relative and local refs of their own.
    _write_yaml(
        tmp_path / "api.yaml",
        {
            "openapi": "3.0.3",
            "info": {"title": "Split", "version": "1"},
            "servers": [{"url": "https://api.example.com"}],
            "paths": {"/users/{name}": {"$ref": "./paths/user.yaml"}},
        },
    )
    _write_yaml(
        tmp_path / "paths" / "user.yaml",
        {
            "get": {
                "operationId": "getUser",
                "parameters": [{"name": "name", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {"application/json": {"schema": {"$ref": "../schemas/user.yaml#/User"}}},
                    }
                },
            }
        },
    )
    _write_yaml(
        tmp_path / "schemas" / "user.yaml",
        {
            "User": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}, "perf": {"$ref": "#/Perf"}}},
            "Perf": {"type": "object", "properties": {"rating": {"type": "integer"}}},
        },
    )
    document = load_spec(str(tmp_path / "api.yaml"))
    assert len(document["x-mcpforge-external"]) == 2
    spec, base_url = normalize_spec(document, source=str(tmp_path / "api.yaml"))
    from mcpforge.tools import build_catalog

    tool = build_catalog(spec, base_url).tools[0]
    assert tool.name == "get_user"
    output = tool.output_schema
    from mcpforge.schema import validate

    assert validate({"id": "x", "perf": {"rating": 1}}, output, root=output) == []
    assert validate({"id": "x", "perf": {"rating": "high"}}, output, root=output) != []


def test_split_spec_refs_may_not_leave_the_spec_folder(tmp_path):
    (tmp_path / "secret.yaml").write_text('{"User": {"type": "string"}}', encoding="utf-8")
    spec_dir = tmp_path / "spec"
    _write_yaml(
        spec_dir / "api.yaml",
        {
            "openapi": "3.0.3",
            "info": {"title": "Escape", "version": "1"},
            "paths": {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "../secret.yaml#/User"}}}}}}}},
        },
    )
    with pytest.raises(SpecError, match="outside the spec's folder"):
        load_spec(str(spec_dir / "api.yaml"))
    _write_yaml(
        spec_dir / "abs.yaml",
        {"openapi": "3.0.3", "info": {"title": "A", "version": "1"}, "paths": {"/x": {"$ref": "file:///etc/passwd"}}},
    )
    with pytest.raises(SpecError, match="relative file path"):
        load_spec(str(spec_dir / "abs.yaml"))


def test_split_spec_from_url_stays_on_the_same_origin(monkeypatch):
    from mcpforge import spec as spec_module
    from mcpforge.tools import build_catalog

    files = {
        "https://specs.example.com/v1/api.json": {
            "openapi": "3.0.3",
            "info": {"title": "Remote", "version": "1"},
            "paths": {"/a": {"$ref": "paths/a.json"}},
        },
        "https://specs.example.com/v1/paths/a.json": {
            "get": {"operationId": "getA", "responses": {"200": {"description": "ok"}}}
        },
    }
    fetched = []

    def fake_read(source, max_bytes, budget):
        fetched.append(source)
        return files[source]

    monkeypatch.setattr(spec_module, "_read_document", fake_read)
    document = load_spec("https://specs.example.com/v1/api.json")
    assert fetched == ["https://specs.example.com/v1/api.json", "https://specs.example.com/v1/paths/a.json"]
    assert document["paths"]["/a"] == {"$ref": "#/x-mcpforge-external/d0"}
    # Another website is never fetched: that part is ignored with a warning and
    # the rest of the API still works (Canada's weather API, USGS Landsat).
    root = files["https://specs.example.com/v1/api.json"]
    root["paths"]["/b"] = {"$ref": "https://evil.example.net/p.json"}
    root["paths"]["/c"] = {
        "get": {
            "operationId": "getC",
            "parameters": [{"$ref": "//evil.example.net/p.yaml#/sortby"}, {"name": "q", "in": "query"}],
            "responses": {"200": {"description": "ok"}, "400": {"$ref": "https://evil.example.net/e.yaml"}},
        }
    }
    fetched.clear()
    spec, _ = normalize_spec(load_spec("https://specs.example.com/v1/api.json"), "https://api.example.com")
    assert not any("evil" in url for url in fetched)
    catalog = build_catalog(spec, "https://api.example.com")
    assert [tool.name for tool in catalog.tools] == ["get_a", "get_c"]
    assert list(catalog.tools[1].input_schema["properties"]) == ["q"]
    notes = [warning for warning in catalog.warnings if "another website and was not fetched" in warning]
    assert len(notes) == 3 and "'https://evil.example.net/p.yaml#/sortby'" in notes[2]


def test_empty_server_url_means_the_folder_of_the_spec():
    # data.europa.eu: the spec file's own name must not become part of the API address.
    document = {"openapi": "3.0.3", "info": {"title": "E", "version": "1"}, "servers": [{"url": ""}], "paths": {}}
    _, base = normalize_spec(document, source="https://data.example.eu/api/hub/openapi.yaml")
    assert base == "https://data.example.eu/api/hub"


def test_split_spec_shares_the_size_budget(tmp_path):
    _write_yaml(
        tmp_path / "api.yaml",
        {"openapi": "3.0.3", "info": {"title": "Big", "version": "1"}, "paths": {"/x": {"$ref": "big.yaml"}}},
    )
    (tmp_path / "big.yaml").write_text('{"get": {"description": "' + "x" * 5000 + '"}}', encoding="utf-8")
    with pytest.raises(SpecError, match="exceed|exceeds"):
        load_spec(str(tmp_path / "api.yaml"), max_bytes=3000)
    assert "x-mcpforge-external" in load_spec(str(tmp_path / "api.yaml"), max_bytes=20000)


def test_missing_servers_default_to_the_spec_origin():
    # OpenAPI 3: no servers means a default server URL of "/", relative to the
    # spec document (Spaceflight News, Fake REST API).
    document = {
        "openapi": "3.0.3",
        "info": {"title": "No servers", "version": "1"},
        "paths": {"/v4/articles/": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    _, base = normalize_spec(document, source="https://api.example.com/v4/schema/")
    assert base == "https://api.example.com"
    _, base = normalize_spec(document, source="spec.json")
    assert base == ""
    _, base = normalize_spec(document)
    assert base == ""
    # Operations that disagree on their own servers keep needing --base-url.
    split = json.loads(json.dumps(document))
    split["paths"]["/a"] = {"get": {"servers": [{"url": "https://a.example.com"}], "responses": {"200": {"description": "ok"}}}}
    _, base = normalize_spec(split, source="https://api.example.com/v4/schema/")
    assert base == ""


def test_bundler_leaves_refs_in_extensions_and_literals_alone(tmp_path):
    # The Spotify spec keeps a stray file ref inside an x- extension; it is
    # never resolved, so it must not stop the spec from loading.
    spec_dir = tmp_path / "spec"
    _write_yaml(
        spec_dir / "api.yaml",
        {
            "openapi": "3.0.3",
            "info": {"title": "Ext", "version": "1"},
            "components": {"x-policy": {"$ref": "../policies.yaml"}},
            "paths": {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {"application/json": {"example": {"$ref": "../nope.yaml"}}}}}}}},
        },
    )
    document = load_spec(str(spec_dir / "api.yaml"))
    assert "x-mcpforge-external" not in document
    assert document["components"]["x-policy"] == {"$ref": "../policies.yaml"}


def test_bundler_follows_refs_in_map_entries_named_like_keywords(tmp_path):
    # Azure ARM specs put the shared error schema under responses."default";
    # "default" there is a response name, not the literal "default" keyword.
    spec_dir = tmp_path / "spec"
    _write_yaml(spec_dir / "common.yaml", {"Error": {"type": "object", "properties": {"code": {"type": "string"}}}})
    _write_yaml(
        spec_dir / "api.yaml",
        {
            "openapi": "3.0.3",
            "info": {"title": "Arm", "version": "1"},
            "servers": [{"url": "https://api.example.com"}],
            "paths": {"/x": {"get": {"responses": {
                "200": {"description": "ok", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"value": {"$ref": "common.yaml#/Error"}}}}}},
                "default": {"description": "error", "content": {"application/json": {"schema": {"$ref": "common.yaml#/Error"}}}},
            }}}},
        },
    )
    spec, _ = normalize_spec(load_spec(str(spec_dir / "api.yaml")))
    responses = spec["paths"]["/x"]["get"]["responses"]
    assert responses["default"]["content"]["application/json"]["schema"]["$ref"].startswith("#/x-mcpforge-external/")
    value = responses["200"]["content"]["application/json"]["schema"]["properties"]["value"]
    assert value["$ref"].startswith("#/x-mcpforge-external/")


def test_dangling_ref_under_a_default_response_is_relaxed():
    doc = minimal_openapi()
    doc["paths"]["/items"]["get"]["responses"]["default"] = {"$ref": "#/components/responses/400"}
    spec, _ = normalize_spec(doc)
    assert spec["paths"]["/items"]["get"]["responses"]["default"] == {}
    assert spec["x-mcpforge-warnings"]


def test_directory_copies_resolve_relative_urls_against_x_origin():
    # APIs.guru serves a copy of OpenFEC's spec; its relative server "/v1"
    # belongs to the origin recorded in info.x-origin, not to the mirror.
    document = {
        "openapi": "3.0.0",
        "info": {"title": "FEC", "version": "1", "x-origin": [{"format": "openapi", "url": "https://api.open.fec.gov/swagger/"}]},
        "servers": [{"url": "/v1"}],
        "paths": {"/candidates/": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    mirror = "https://api.apis.guru/v2/specs/fec.gov/1.0/openapi.json"
    assert normalize_spec(document, source=mirror)[1] == "https://api.open.fec.gov/v1"
    swagger = {
        "swagger": "2.0",
        "info": {"title": "S", "version": "1", "x-origin": {"url": "https://api.example.org/docs/swagger.json"}},
        "basePath": "/api",
        "paths": {},
    }
    assert normalize_spec(swagger, source=mirror)[1] == "https://api.example.org/api"
    assert normalize_spec({**document, "info": {"title": "F", "version": "1"}}, source=mirror)[1] == "https://api.apis.guru/v1"


def test_bundler_accepts_yaml_number_keys(tmp_path):
    # YAML response codes load as integers (geo.api.gouv.fr).
    (tmp_path / "api.yaml").write_text(
        "openapi: 3.0.0\ninfo: {title: Geo, version: '1'}\nservers: [{url: 'https://geo.example.fr'}]\n"
        "paths:\n  /communes:\n    get:\n      responses:\n        200:\n          description: ok\n"
        "          content: {application/json: {schema: {$ref: 'schemas.yaml#/Commune'}}}\n",
        encoding="utf-8",
    )
    (tmp_path / "schemas.yaml").write_text("Commune: {type: object}\n", encoding="utf-8")
    document = load_spec(str(tmp_path / "api.yaml"))
    assert document["paths"]["/communes"]["get"]["responses"][200]["content"]["application/json"]["schema"] == {
        "$ref": "#/x-mcpforge-external/d0/Commune"
    }


def test_split_spec_with_more_than_500_files_loads(tmp_path, monkeypatch):
    # The official Lichess spec is split over 574 files; the old cap of 500
    # refused it. The cap still stops a runaway spec.
    import mcpforge.spec as spec_module
    from mcpforge.tools import build_catalog

    paths = {}
    for i in range(600):
        (tmp_path / f"p{i}.yaml").write_text(
            f"get:\n  operationId: op{i}\n  responses:\n    '200':\n      description: ok\n"
        )
        paths[f"/p{i}"] = {"$ref": f"./p{i}.yaml"}
    root = tmp_path / "openapi.json"
    root.write_text(json.dumps({"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths}))
    spec, _ = normalize_spec(load_spec(str(root)))
    assert len(build_catalog(spec, "https://x.example").tools) == 600
    monkeypatch.setattr(spec_module, "MAX_EXTERNAL_DOCUMENTS", 100)
    with pytest.raises(SpecError, match="more than 100 external documents"):
        load_spec(str(root))


def test_a_spec_download_that_is_cut_off_is_fetched_again(monkeypatch):
    # GitHub's 12 MB spec: a dropped connection was reported as "not valid JSON".
    body = json.dumps(minimal_openapi()).encode("utf-8")
    cuts = [len(body) // 2]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: cuts.pop()] if cuts else body)

    monkeypatch.setattr("mcpforge.spec.time.sleep", lambda seconds: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert load_spec(f"http://127.0.0.1:{server.server_address[1]}/spec")["openapi"] == "3.0.3"
        assert not cuts
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
