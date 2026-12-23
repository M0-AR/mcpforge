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


def test_swagger_without_host_has_no_base():
    doc = swagger_document()
    del doc["host"]
    spec, base = normalize_spec(doc)
    assert base == ""
    assert "servers" not in spec


def test_swagger_builds_catalog():
    from mcpforge.tools import build_catalog

    spec, base = normalize_spec(swagger_document())
    catalog = build_catalog(spec, base)
    names = {tool.name for tool in catalog.tools}
    assert names == {"get_widget", "update_widget", "upload", "form"}
    get_tool = catalog.get("get_widget")
    assert [param.arg for param in get_tool.params] == ["id", "tags"]
    assert get_tool.params[1].explode is True
    assert get_tool.output_schema["$ref"] == "#/$defs/Widget"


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
