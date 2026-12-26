import pytest

from mcpforge.errors import SpecError
from mcpforge.schema import MAX_SCHEMA_DEPTH, RefCollector, is_valid, validate


def test_ref_collector_bundles_nested_and_recursive_defs():
    spec = {
        "components": {
            "schemas": {
                "Node": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {
                        "name": {"type": "string"},
                        "child": {"$ref": "#/components/schemas/Node"},
                        "tag": {"$ref": "#/components/schemas/Tag"},
                    },
                },
                "Tag": {"type": "object", "properties": {"label": {"type": "string"}}},
                "Tag_2": {"type": "string"},
            }
        }
    }
    collector = RefCollector(spec)
    converted = collector.convert({"$ref": "#/components/schemas/Node"})
    assert converted["$ref"] == "#/$defs/Node"
    assert "Node" in collector.defs
    node = collector.defs["Node"]
    assert node["properties"]["child"]["$ref"] == "#/$defs/Node"
    assert node["properties"]["tag"]["$ref"] == "#/$defs/Tag"
    assert "Tag" in collector.defs
    assert is_valid({"name": "root", "child": {"name": "leaf"}}, converted, root={**converted, "$defs": collector.defs})
    assert not is_valid({"name": "root", "child": {"name": 5}}, converted, root={**converted, "$defs": collector.defs})


def test_ref_collector_duplicate_safe_keys_get_suffixes():
    spec = {
        "a": {"type": "string"},
        "b": {"type": "integer"},
        "nested": {"$ref": "#/a", "description": "linked"},
    }
    collector = RefCollector(spec)
    out = collector.convert({"anyOf": [{"$ref": "#/a"}, {"$ref": "#/b"}]})
    assert out["anyOf"][0]["$ref"] == "#/$defs/a"
    assert out["anyOf"][1]["$ref"] == "#/$defs/b"
    with_desc = collector.convert({"$ref": "#/nested"})
    assert with_desc == {"$ref": "#/$defs/nested"}
    assert collector.defs["nested"]["$ref"] == "#/$defs/a"
    assert collector.defs["nested"]["description"] == "linked"


def test_ref_collector_key_collision_suffix():
    spec = {"a/b": {"type": "string"}, "a_b": {"type": "integer"}}
    collector = RefCollector(spec)
    collector.convert({"allOf": [{"$ref": "#/a~1b"}, {"$ref": "#/a_b"}]})
    assert collector.defs["a_b"] == {"type": "string"}
    assert collector.defs["a_b_2"] == {"type": "integer"}


def test_ref_collector_rejects_external_refs():
    collector = RefCollector({})
    with pytest.raises(SpecError):
        collector.convert({"$ref": "https://example.com/schema.json"})


def test_ref_collector_normalizes_swagger_constructs():
    spec = {
        "components": {
            "schemas": {
                "Thing": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "nullable": True,
                            "description": "clean\u202etext\x07",
                            "title": "Na\x00me",
                        },
                        "count": {
                            "type": "integer",
                            "minimum": 1,
                            "exclusiveMinimum": True,
                            "maximum": 10,
                            "exclusiveMaximum": True,
                        },
                        "file": {"type": "file"},
                        "items": {"type": "array", "items": [{"type": "string"}, {"type": "integer"}]},
                    },
                }
            }
        }
    }
    collector = RefCollector(spec)
    out = collector.convert({"$ref": "#/components/schemas/Thing"})
    props = collector.defs["Thing"]["properties"]
    assert props["name"]["type"] == ["string", "null"]
    assert props["name"]["description"] == "cleantext"
    assert props["name"]["title"] == "Name"
    assert props["count"]["exclusiveMinimum"] == 1
    assert "minimum" not in props["count"]
    assert props["count"]["exclusiveMaximum"] == 10
    assert "maximum" not in props["count"]
    assert props["file"] == {"type": "string"}
    assert props["items"]["prefixItems"] == [{"type": "string"}, {"type": "integer"}]
    assert props["items"]["items"] is False
    assert out["$ref"] == "#/$defs/Thing"


def test_nullable_ref_wraps_anyof():
    spec = {"components": {"schemas": {"A": {"type": "string"}}}}
    collector = RefCollector(spec)
    out = collector.convert({"$ref": "#/components/schemas/A", "nullable": True})
    assert out["anyOf"][1] == {"type": "null"}
    assert out["anyOf"][0]["$ref"] == "#/$defs/A"


def test_validate_types_and_required():
    schema = {
        "type": "object",
        "required": ["name", "count"],
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "minLength": 2, "maxLength": 5, "pattern": "^[a-z]+$"},
            "count": {"type": "integer", "minimum": 1, "maximum": 10},
            "ratio": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1},
            "flag": {"type": "boolean"},
            "nothing": {"type": "null"},
            "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3, "uniqueItems": True},
            "choice": {"enum": ["a", 1, None, True]},
            "fixed": {"const": "yes"},
        },
    }
    assert validate({"name": "abc", "count": 2}, schema) == []
    assert validate({"name": "abc", "count": True}, schema)
    assert validate({"name": "a", "count": 2}, schema)
    assert validate({"name": "ABCD", "count": 2}, schema)
    assert validate({"name": "abcdef", "count": 2}, schema)
    assert validate({"name": "abc"}, schema)
    assert validate({"name": "abc", "count": 2, "extra": 1}, schema)
    assert validate({"name": "abc", "count": 2, "ratio": 0}, schema)
    assert validate({"name": "abc", "count": 2, "ratio": 1}, schema)
    assert validate({"name": "abc", "count": 2, "ratio": float("nan")}, schema)
    assert validate({"name": "abc", "count": 2, "flag": 1}, schema)
    assert validate({"name": "abc", "count": 2, "nothing": 0}, schema)
    assert validate({"name": "abc", "count": 2, "tags": []}, schema)
    assert validate({"name": "abc", "count": 2, "tags": ["a", "a"]}, schema)
    assert validate({"name": "abc", "count": 2, "tags": ["a", "b", "c", "d"]}, schema)
    assert validate({"name": "abc", "count": 2, "tags": ["a", 1]}, schema)
    assert validate({"name": "abc", "count": 2, "choice": 1}, schema) == []
    assert validate({"name": "abc", "count": 2, "choice": True}, schema) == []
    assert validate({"name": "abc", "count": 2, "choice": 1.0}, schema) == []
    assert validate({"name": "abc", "count": 2, "choice": "b"}, schema)
    assert validate({"name": "abc", "count": 2, "fixed": "no"}, schema)


def test_validate_additional_properties_schema_and_pattern_properties():
    schema = {
        "type": "object",
        "properties": {"known": {"type": "integer"}},
        "patternProperties": {"^x_": {"type": "string"}},
        "additionalProperties": {"type": "boolean"},
        "minProperties": 1,
        "maxProperties": 4,
    }
    assert validate({"known": 1, "x_a": "s", "other": True}, schema) == []
    assert validate({"known": 1, "x_a": 2}, schema)
    assert validate({"known": 1, "other": 3}, schema)
    assert validate({}, schema)
    assert validate({"a": True, "b": True, "c": True, "d": True, "e": True}, schema)


def test_validate_dependencies_and_property_names():
    schema = {
        "type": "object",
        "dependentRequired": {"credit_card": ["billing_address"]},
        "dependentSchemas": {
            "credit_card": {"properties": {"billing_address": {"type": "string"}}, "required": ["billing_address"]}
        },
        "propertyNames": {"pattern": "^[a-z_]+$"},
    }
    assert validate({"credit_card": "123", "billing_address": "x"}, schema) == []
    assert validate({"credit_card": "123"}, schema)
    assert validate({"credit_card": "123", "billing_address": "x", "Bad": 1}, schema)


def test_validate_arrays_prefix_items_contains():
    schema = {
        "type": "array",
        "prefixItems": [{"type": "string"}, {"type": "integer"}],
        "items": {"type": "boolean"},
        "contains": {"const": True},
        "minContains": 1,
        "maxContains": 2,
    }
    assert validate(["a", 1, True, False], schema) == []
    assert validate(["a", 1, True, True, False], schema) == []
    assert validate(["a", 1, True, True, True, False], schema)
    assert validate(["a", 1, False], schema)
    assert validate(["a", "b"], schema)
    assert validate(["a", 1, 2], schema)


def test_validate_legacy_items_list_and_additional_items():
    schema = {"type": "array", "items": [{"type": "string"}], "additionalItems": {"type": "integer"}}
    assert validate(["a", 1], schema) == []
    assert validate(["a", "b"], schema)
    schema_no_extra = {"type": "array", "items": [{"type": "string"}], "additionalItems": False}
    assert validate(["a", 1], schema_no_extra)


def test_validate_combinators():
    schema = {
        "allOf": [{"type": "object"}, {"required": ["a"]}],
        "anyOf": [{"required": ["b"]}, {"required": ["c"]}],
        "oneOf": [{"required": ["d"]}, {"required": ["e"]}],
        "not": {"required": ["forbidden"]},
        "if": {"properties": {"mode": {"const": "strict"}}, "required": ["mode"]},
        "then": {"required": ["strict_value"]},
        "else": {"required": ["loose_value"]},
    }
    assert validate({"a": 1, "c": 1, "d": 1, "loose_value": 1}, schema) == []
    assert validate({"a": 1, "b": 1, "c": 1, "d": 1, "loose_value": 1}, schema) == []
    bad_any = validate({"a": 1, "d": 1, "loose_value": 1}, schema)
    assert any("anyOf" in error for error in bad_any)
    bad_one = validate({"a": 1, "c": 1, "d": 1, "e": 1, "loose_value": 1}, schema)
    assert any("oneOf" in error for error in bad_one)
    bad_not = validate({"a": 1, "c": 1, "d": 1, "loose_value": 1, "forbidden": 1}, schema)
    assert any("must not match" in error for error in bad_not)
    bad_if = validate({"a": 1, "c": 1, "d": 1, "mode": "strict"}, schema)
    assert any("strict_value" in error for error in bad_if)


def test_validate_refs_and_bool_schemas():
    root = {
        "$defs": {"Num": {"type": "number", "minimum": 0}},
        "type": "object",
        "properties": {"n": {"$ref": "#/$defs/Num"}, "anything": True, "nothing": False},
    }
    assert validate({"n": 1, "anything": {"x": 1}}, root, root=root) == []
    assert validate({"n": -1, "anything": 1}, root, root=root)
    assert validate({"n": 1, "nothing": 1}, root, root=root)
    assert is_valid(5, True)
    assert not is_valid(5, False)
    unresolvable = validate(1, {"$ref": "#/$defs/Missing"})
    assert any("unresolvable" in error for error in unresolvable)


def test_validate_multiple_of_and_max_errors():
    schema = {"type": "number", "multipleOf": 0.5}
    assert validate(1.5, schema) == []
    assert validate(1.2, schema)
    errors = validate({"a": "x", "b": "y", "c": "z"}, {"type": "object", "properties": {k: {"type": "integer"} for k in "abc"}}, max_errors=1)
    assert len(errors) == 1


def test_validate_recursive_self_reference_does_not_hang():
    root = {"$defs": {"A": {"anyOf": [{"$ref": "#/$defs/A"}, {"type": "string"}]}}}
    schema = {"$ref": "#/$defs/A"}
    assert validate("ok", schema, root=root) == []
    errors = validate(5, schema, root=root)
    assert any("anyOf" in error for error in errors)
    assert MAX_SCHEMA_DEPTH > 0


def test_portable_pattern_removes_needless_escapes_and_drops_uncompilable():
    from mcpforge.schema import portable_pattern

    # Needless escapes that an ECMA-262 "u" regex (Ajv) rejects are removed.
    assert portable_pattern(r"[a-zA-Z0-9\-\_\.]+") == r"[a-zA-Z0-9\-_\.]+"
    assert portable_pattern(r"^[a-zA-Z0-9_\-\:]+$") == r"^[a-zA-Z0-9_\-:]+$"
    assert portable_pattern(r"arn:[a-z\-]+:s3\/x") == r"arn:[a-z\-]+:s3\/x"
    assert portable_pattern(r"a\-b\ c") == "a-b c"
    assert portable_pattern(r"\Aab\Z") == "^ab$"
    # Meaningful escapes stay.
    assert portable_pattern(r"^\d{3}\.\$\[x\]$") == r"^\d{3}\.\$\[x\]$"
    assert portable_pattern(r"[^\]]") == r"[^\]]"
    # Literal brackets outside a class are escaped; quantifiers are kept.
    assert portable_pattern(r"^(?:[a-z{]|{org_id}|x{2}|y{1,}|z{1,3})*$") == r"^(?:[a-z{]|\{org_id\}|x{2}|y{1,}|z{1,3})*$"
    assert portable_pattern("a]") == r"a\]"
    # A pattern Python cannot compile (Java's \p{Print}) is dropped, and the
    # converted schema then has no pattern at all.
    assert portable_pattern(r"\p{Print}+") is None
    # Python-only groups: one of these made a client reject PeeringDB's whole tool list.
    assert portable_pattern(r"(?i)^([0-9a-f]{2}[-:]){5}[0-9a-f]{2}$") is None
    # Named groups are spelled differently in the two; the name changes no match.
    assert portable_pattern(r"^(?P<year>\d{4})-(?<img>\d+)$") == r"^(\d{4})-(\d+)$"
    assert portable_pattern(r"(?P<a>x)(?P=a)") is None
    assert portable_pattern(r"(?<a>x)\k<a>") is None
    assert portable_pattern(r"^(?=a)(?!b)(?<=c)(?<!d)(?:e)[(?i)]\(\?i$") == r"^(?=a)(?!b)(?<=c)(?<!d)(?:e)[(?i)]\(\?i$"
    assert portable_pattern(5) is None
    converted = RefCollector({}).convert({"type": "string", "pattern": r"\p{Print}+"})
    assert converted == {"type": "string"}
    converted = RefCollector({}).convert(
        {"type": "object", "patternProperties": {r"^x\-": {"type": "string"}}, "properties": {"a": {"pattern": r"a\_b"}}}
    )
    assert list(converted["patternProperties"]) == ["^x-"]
    assert converted["properties"]["a"]["pattern"] == "a_b"
    # Unchanged meaning: the portable form matches exactly what the original did.
    import re

    for original in [r"[a-zA-Z0-9\-\_\.]+", r"^[A-Za-z0-9\+\:\/\=\?\#-_]+$", r"a\-b\ c"]:
        portable = portable_pattern(original)
        for sample in ["a-b c", "abc_1.-", "x:y/z=?#", "-", "a_b", "ab"]:
            assert bool(re.search(original, sample)) == bool(re.search(portable, sample))


def test_non_json_schema_type_names_are_mapped_or_dropped():
    # GitLab uses "text", Jikan "float"; left as they are, they make the whole
    # tool schema invalid for clients and reject every value here.
    convert = RefCollector({}).convert
    assert convert({"type": "text"}) == {"type": "string"}
    assert convert({"type": ["float", "null"]}) == {"type": ["number", "null"]}
    assert convert({"type": "int"}) == {"type": "integer"}
    assert convert({"type": "file"}) == {"type": "string"}
    assert convert({"type": "weird", "minLength": 1}) == {"minLength": 1}
    assert convert({"type": ["weird", "null"]}) == {}
    assert validate("hello", convert({"type": "text"})) == []
    assert validate(1.5, convert({"type": ["float", "null"]})) == []


def test_multiple_of_uses_exact_decimal_arithmetic():
    # Frankfurter rates are declared multipleOf 0.00001; in binary floats
    # 152.3 / 0.00001 is 15229999.999999998, which is not whole.
    schema = {"type": "number", "multipleOf": 0.00001}
    assert validate(152.3, schema) == []
    assert validate(16255.83, schema) == []
    assert validate(0.3, {"multipleOf": 0.1}) == []
    assert validate(152.300001, schema) != []
    assert validate(7, {"multipleOf": 2}) != []
    assert validate(10, {"multipleOf": 2.5}) == []
    assert validate(1e300, schema) == []


def test_one_of_becomes_any_of_so_overlapping_branches_are_accepted():
    # PotterDB: id is oneOf uuid / slug. format only annotates, so every slug
    # matches both branches and a strict oneOf rejects all of them.
    convert = RefCollector({}).convert
    converted = convert(
        {"oneOf": [{"type": "string", "format": "uuid"}, {"type": "string", "pattern": "^[a-z-]+$"}]}
    )
    assert "oneOf" not in converted
    assert validate("harry-potter", converted) == []
    assert validate(7, converted) != []
    both = convert({"anyOf": [{"type": "string"}], "oneOf": [{"minLength": 2}], "allOf": [{"maxLength": 5}]})
    assert both["anyOf"] == [{"type": "string"}]
    assert {"anyOf": [{"minLength": 2}]} in both["allOf"] and {"maxLength": 5} in both["allOf"]
    assert validate("a", both) != [] and validate("abc", both) == [] and validate("abcdef", both) != []
    nullable = convert({"type": "object", "nullable": True, "oneOf": [{"type": "object", "required": ["a"]}]})
    assert validate(None, nullable) == []
    assert validate({"a": 1}, nullable) == []
    assert validate({"b": 1}, nullable) != []


def test_an_empty_choice_list_is_ignored():
    # Bluesky: "oneOf": [] is not valid JSON Schema and would refuse every value.
    node = {"type": "object", "oneOf": [], "allOf": [], "anyOf": []}
    assert RefCollector({}).convert(node) == {"type": "object"}
