import pytest

from mcpforge.errors import SpecError
from mcpforge.schema import validate
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.tools import build_catalog, sanitize_text


@pytest.fixture
def widgets_catalog(example_spec_path):
    spec, base_url = normalize_spec(load_spec(example_spec_path))
    return build_catalog(spec, base_url)


def minimal_spec(paths=None, components=None, security=None):
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Mini API", "version": "2.0"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": paths or {},
    }
    if components is not None:
        spec["components"] = components
    if security is not None:
        spec["security"] = security
    return spec


def test_widgets_catalog_basics(widgets_catalog):
    catalog = widgets_catalog
    assert catalog.name == "widgets-api"
    assert catalog.title == "Widgets API"
    assert catalog.version == "1.0.0"
    assert catalog.base_url == "https://api.example.com/v1"
    assert [tool.name for tool in catalog.tools] == [
        "list_widgets",
        "create_widget",
        "get_widget",
        "update_widget",
        "delete_widget",
    ]
    assert "5" in catalog.instructions
    assert catalog.get("get_widget") is not None
    assert catalog.get("missing") is None


def test_widgets_annotations_and_schemas(widgets_catalog):
    tools = {tool.name: tool for tool in widgets_catalog.tools}
    list_tool = tools["list_widgets"]
    assert list_tool.method == "GET"
    assert list_tool.annotations == {
        "title": "List widgets",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }
    assert list_tool.input_schema["type"] == "object"
    assert list_tool.input_schema["additionalProperties"] is False
    assert "required" not in list_tool.input_schema
    assert set(list_tool.input_schema["properties"]) == {"limit", "color"}
    assert list_tool.input_schema["properties"]["limit"]["type"] == "integer"
    assert list_tool.input_schema["properties"]["color"]["enum"] == ["red", "green", "blue"]
    assert list_tool.body_arg is None
    assert list_tool.output_schema["type"] == "object"
    assert "WidgetList" in list_tool.output_schema["$defs"]
    assert "Widget" in list_tool.output_schema["$defs"]
    assert list_tool.to_mcp()["outputSchema"] == list_tool.output_schema

    create_tool = tools["create_widget"]
    assert create_tool.method == "POST"
    assert create_tool.body_arg == "body"
    assert create_tool.body_kind == "json"
    assert create_tool.body_required is True
    assert create_tool.input_schema["required"] == ["body"]
    assert create_tool.input_schema["properties"]["body"]["$ref"] == "#/$defs/WidgetInput"
    assert "WidgetInput" in create_tool.input_schema["$defs"]
    assert create_tool.output_schema["type"] == "object"
    assert create_tool.annotations["readOnlyHint"] is False
    assert create_tool.annotations["destructiveHint"] is True
    assert create_tool.annotations["idempotentHint"] is False

    get_tool = tools["get_widget"]
    assert get_tool.input_schema["required"] == ["id"]
    assert get_tool.input_schema["properties"]["id"]["minLength"] == 1
    assert get_tool.params[0].location == "path"
    assert get_tool.params[0].required is True
    assert get_tool.annotations["idempotentHint"] is True

    update_tool = tools["update_widget"]
    assert update_tool.method == "PUT"
    assert update_tool.annotations["readOnlyHint"] is False
    assert update_tool.annotations["destructiveHint"] is True
    assert update_tool.annotations["idempotentHint"] is True

    delete_tool = tools["delete_widget"]
    assert delete_tool.method == "DELETE"
    assert delete_tool.output_schema is None
    assert delete_tool.body_arg is None
    assert delete_tool.annotations["destructiveHint"] is True
    assert delete_tool.annotations["idempotentHint"] is True
    assert "outputSchema" not in delete_tool.to_mcp()

    for tool in widgets_catalog.tools:
        mcp = tool.to_mcp()
        assert set(mcp) <= {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}
        assert mcp["name"] == tool.name
        assert mcp["title"] == tool.title
        assert len(mcp["name"]) <= 64
        assert all(isinstance(value, bool) for key, value in mcp["annotations"].items() if key != "title")


def test_selection_filters(example_spec_path):
    spec, base = normalize_spec(load_spec(example_spec_path))
    assert base.endswith("/v1")
    only_get = build_catalog(spec, base, methods=["GET"])
    assert {tool.name for tool in only_get.tools} == {"list_widgets", "get_widget"}
    only_post_delete = build_catalog(spec, base, methods=["post", "delete"])
    assert {tool.name for tool in only_post_delete.tools} == {"create_widget", "delete_widget"}
    included = build_catalog(spec, base, include=[r"^get_"])
    assert [tool.name for tool in included.tools] == ["get_widget"]
    excluded = build_catalog(spec, base, exclude=["delete", "update"])
    assert {tool.name for tool in excluded.tools} == {"list_widgets", "create_widget", "get_widget"}
    by_tag = build_catalog(spec, base, tags=["widgets"])
    assert len(by_tag.tools) == 5
    assert build_catalog(spec, base, tags=["nope"]).tools == []
    limited = build_catalog(spec, base, max_tools=2)
    assert len(limited.tools) == 2
    assert any("truncated" in warning for warning in limited.warnings)
    with pytest.raises(SpecError):
        build_catalog(spec, base, max_tools=0)
    with pytest.raises(SpecError):
        build_catalog(spec, base, methods=["trace"])
    with pytest.raises(SpecError):
        build_catalog(spec, base, include=["["])


def test_instructions_override_and_name():
    spec = minimal_spec()
    catalog = build_catalog(spec, "https://api.example.com", name="custom name", instructions="Use carefully\u202e.")
    assert catalog.name == "custom-name"
    assert catalog.instructions == "Use carefully."
    assert catalog.tools == []
    assert catalog.warnings == []


def test_sanitize_text():
    assert sanitize_text(None, 100) == ""
    assert sanitize_text(" a\r\n b\r\n\r\n\r\nc\u200b\x00 ", 100) == "a\n b\n\nc"
    truncated = sanitize_text("abcdefghij", 8)
    assert len(truncated) <= 8
    assert truncated.endswith("...")
    assert sanitize_text("abc", 0) == "..."


def test_name_collisions_and_long_names():
    paths = {}
    for index in range(2):
        paths[f"/dup{index}"] = {
            "get": {
                "operationId": "duplicate",
                "summary": f"Dup {index}",
                "responses": {"200": {"description": "ok"}},
            }
        }
    paths["/digits"] = {
        "get": {"operationId": "123 start", "responses": {"200": {"description": "ok"}}}
    }
    long_id = "very_long_operation_" + "x" * 80
    paths["/long"] = {
        "get": {"operationId": long_id, "responses": {"200": {"description": "ok"}}}
    }
    paths["/items/{item_id}"] = {
        "get": {"responses": {"200": {"description": "ok"}}}
    }
    catalog = build_catalog(minimal_spec(paths=paths), "https://api.example.com")
    names = [tool.name for tool in catalog.tools]
    assert names[0] == "duplicate"
    assert names[1] == "duplicate_2"
    assert names[2] == "op_123_start"
    assert len(names[3]) <= 64
    assert names[3] != long_id and names[3].startswith("very_long_operation")
    assert names[4] == "get_items_by_item_id"
    item_tool = catalog.get("get_items_by_item_id")
    assert item_tool.input_schema["required"] == ["item_id"]
    assert any("not declared as a parameter" in warning for warning in catalog.warnings)
    assert all(len(name) <= 64 for name in names)


def test_parameter_name_clash_preserves_both():
    spec = minimal_spec(
        paths={
            "/items/{id}": {
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "get": {
                    "operationId": "fetch",
                    "parameters": [
                        {"name": "id", "in": "query", "schema": {"type": "string"}},
                        {"name": "id", "in": "header", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                },
            }
        }
    )
    catalog = build_catalog(spec, "https://api.example.com")
    tool = catalog.get("fetch")
    args = {param.location: param.arg for param in tool.params}
    assert args["path"] == "id"
    assert args["query"] == "id_query"
    assert args["header"] == "id_header"
    assert set(args.values()) <= set(tool.input_schema["properties"])
    assert any("name clash" in warning for warning in catalog.warnings)


def test_parameter_ref_and_description_and_defaults():
    spec = minimal_spec(
        paths={
            "/search": {
                "get": {
                    "operationId": "search",
                    "parameters": [
                        {"$ref": "#/components/parameters/Query"},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
        components={
            "parameters": {
                "Query": {
                    "name": "q",
                    "in": "query",
                    "required": True,
                    "description": "Search text",
                    "schema": {"type": "string"},
                }
            }
        },
    )
    catalog = build_catalog(spec, "https://api.example.com")
    tool = catalog.get("search")
    assert tool.input_schema["required"] == ["q"]
    assert tool.input_schema["properties"]["q"]["description"] == "Search text"
    assert tool.params[0].style == "form"
    assert tool.params[0].explode is True
    assert tool.annotations["title"] == "search"


def test_body_selection_precedence_and_kinds():
    def body_spec(content, required=False):
        return minimal_spec(
            paths={
                "/things": {
                    "post": {
                        "operationId": "make_thing",
                        "requestBody": {"required": required, "content": content},
                        "responses": {"200": {"description": "ok"}},
                    }
                }
            }
        )

    mixed = {
        "application/x-www-form-urlencoded": {"schema": {"type": "object"}},
        "application/vnd.api+json": {"schema": {"type": "object", "properties": {"a": {"type": "string"}}}},
    }
    tool = build_catalog(body_spec(mixed, True), "https://api.example.com").get("make_thing")
    assert tool.body_kind == "json"
    assert tool.body_content_type == "application/vnd.api+json"
    assert tool.body_required is True
    assert tool.input_schema["required"] == ["body"]

    form_only = {"application/x-www-form-urlencoded": {"schema": {"type": "object"}}}
    tool = build_catalog(body_spec(form_only), "https://api.example.com").get("make_thing")
    assert tool.body_kind == "form"
    assert tool.input_schema.get("required", []) == []

    multipart = {"multipart/form-data": {"schema": {"type": "object"}}}
    tool = build_catalog(body_spec(multipart), "https://api.example.com").get("make_thing")
    assert tool.body_kind == "multipart"

    raw = {"text/plain": {"schema": {"type": "string"}}}
    tool = build_catalog(body_spec(raw), "https://api.example.com").get("make_thing")
    assert tool.body_kind == "raw"
    assert tool.body_content_type == "text/plain"


def test_output_schema_bool_and_no_body():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Bool", "version": "1"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/yes": {
                "get": {
                    "operationId": "yes",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {"application/json": {"schema": True}},
                        }
                    },
                }
            },
            "/no": {
                "get": {
                    "operationId": "no",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {"application/json": {"schema": False}},
                        }
                    },
                }
            },
            "/blank": {
                "get": {
                    "operationId": "blank",
                    "requestBody": {"content": {}},
                    "responses": {"204": {"description": "empty"}},
                }
            },
        },
    }
    catalog = build_catalog(spec, "https://api.example.com")
    assert catalog.get("yes").output_schema == {}
    assert catalog.get("no").output_schema is None
    assert catalog.get("blank").body_arg is None
    assert catalog.get("blank").output_schema is None


def test_security_inheritance_and_override():
    spec = minimal_spec(
        security=[{"ApiKey": []}],
        components={
            "securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-Key"}}
        },
        paths={
            "/inherited": {
                "get": {"operationId": "inherited", "responses": {"200": {"description": "ok"}}}
            },
            "/public": {
                "get": {
                    "operationId": "public",
                    "security": [],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/other": {
                "get": {
                    "operationId": "other",
                    "security": [{"OAuth": ["read"]}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    )
    catalog = build_catalog(spec, "https://api.example.com")
    assert catalog.get("inherited").security == [{"ApiKey": []}]
    assert catalog.get("public").security == []
    assert catalog.get("other").security == [{"OAuth": ["read"]}]
    assert catalog.security_schemes["ApiKey"]["name"] == "X-Key"


def test_descriptions_sanitized_and_fallbacks():
    spec = minimal_spec(
        paths={
            "/a": {
                "get": {"operationId": "a", "summary": "Sum\u202em\u200bary", "description": "Detailed\x00 text", "responses": {"200": {"description": "ok"}}}
            },
            "/b": {
                "get": {"responses": {"200": {"description": "ok"}}}
            },
        }
    )
    catalog = build_catalog(spec, "https://api.example.com")
    a = catalog.get("a")
    assert a.title == "Summary"
    assert a.description == "Summary\n\nDetailed text"
    b = catalog.get("get_b")
    assert b.title == "get_b"
    assert b.description == "GET /b"


def test_base_url_stripping_and_catalog_empty():
    catalog = build_catalog(minimal_spec(), "https://api.example.com/v1///")
    assert catalog.base_url == "https://api.example.com/v1"
    catalog = build_catalog(minimal_spec(), "")
    assert catalog.base_url == ""


def test_empty_or_invalid_parameter_names_are_skipped_with_warning():
    # Notion's spec declares a header parameter with an empty name; it can never
    # be sent, so it must not become an argument.
    spec = minimal_spec(
        {
            "/pages/{id}": {
                "get": {
                    "operationId": "getPage",
                    "parameters": [
                        {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "Notion-Version", "in": "header", "schema": {"type": "string"}},
                        {"name": "", "in": "header", "schema": {"type": "string"}},
                        {"name": "bad header", "in": "header", "schema": {"type": "string"}},
                        {"name": "  ", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        }
    )
    catalog = build_catalog(spec, "https://api.example.com")
    tool = catalog.get("get_page")
    assert sorted(tool.input_schema["properties"]) == ["Notion-Version", "id"]
    assert [p.name for p in tool.params] == ["id", "Notion-Version"]
    assert sum("empty or invalid name" in w for w in catalog.warnings) == 3


def test_large_output_schema_is_enforced_but_not_advertised():
    big = {
        "type": "object",
        "properties": {f"field_{i}": {"type": "string", "description": "x" * 400} for i in range(200)},
    }
    spec = minimal_spec(
        {
            "/big": {"get": {"operationId": "big", "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": big}}}}}},
            "/small": {"get": {"operationId": "small", "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object"}}}}}}},
        }
    )
    catalog = build_catalog(spec, "https://api.example.com")
    big_tool, small_tool = catalog.get("big"), catalog.get("small")
    assert big_tool.output_schema is not None and big_tool.advertise_output_schema is False
    assert "outputSchema" not in big_tool.to_mcp()
    assert small_tool.to_mcp()["outputSchema"] == {"type": "object"}
    assert any(w.startswith("1 tools have an outputSchema over 64 KiB") and w.endswith(": big") for w in catalog.warnings)


def _spec_returning(schema, components=None):
    op = {"operationId": "op", "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}}
    spec = minimal_spec({"/op": {"get": op}})
    if components:
        spec["components"] = {"schemas": components}
    return spec


def test_output_schema_root_ref_is_inlined_so_clients_see_type_object():
    # Official MCP clients reject the whole tools/list when an outputSchema
    # does not say "type": "object" at its root.
    node = {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}}}
    components = {"Node": node, "Alias": {"$ref": "#/components/schemas/Node"}}
    for name in ("Node", "Alias"):
        spec = _spec_returning({"$ref": f"#/components/schemas/{name}"}, components)
        tool = build_catalog(spec, "https://api.example.com").get("op")
        schema = tool.to_mcp()["outputSchema"]
        assert schema["type"] == "object" and "$ref" not in schema
        assert schema["$defs"]["Node"]["type"] == "object"
        assert validate({"next": {"next": {}}}, schema, root=schema) == []
        assert validate({"next": {"next": 1}}, schema, root=schema) != []


def test_non_object_output_schema_is_enforced_but_not_advertised():
    schemas = [
        {"type": "array", "items": {"type": "integer"}},
        {"type": "string"},
        {"oneOf": [{"type": "object"}, {"type": "array"}]},
    ]
    for schema in schemas:
        catalog = build_catalog(_spec_returning(schema), "https://api.example.com")
        tool = catalog.get("op")
        assert tool.output_schema is not None
        assert "outputSchema" not in tool.to_mcp()
        assert not any("64 KiB" in w for w in catalog.warnings)


def test_checks_stricter_in_clients_are_dropped_from_output_schemas_only():
    rate = {"type": "number", "multipleOf": 0.00001}
    date = {"type": "string", "format": "date-time"}
    schema = {
        "type": "object",
        "properties": {"rate": rate, "count": {"type": "integer", "multipleOf": 5}, "multipleOf": rate, "format": date},
    }
    spec = _spec_returning(schema)
    spec["paths"]["/op"]["get"]["parameters"] = [
        {"name": "step", "in": "query", "schema": {"type": "number", "multipleOf": 0.5}},
        {"name": "since", "in": "query", "schema": date},
    ]
    tool = build_catalog(spec, "https://api.example.com").get("op")
    assert tool.output_schema["properties"] == {
        "rate": {"type": "number"},
        "count": {"type": "integer", "multipleOf": 5},
        "multipleOf": {"type": "number"},
        "format": {"type": "string"},
    }
    assert tool.input_schema["properties"]["step"]["multipleOf"] == 0.5
    assert tool.input_schema["properties"]["since"]["format"] == "date-time"
