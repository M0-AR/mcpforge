from __future__ import annotations

import math

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from mcpforge.schema import RefCollector, is_valid, validate

pytestmark = pytest.mark.property

SETTINGS = settings(
    max_examples=120,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.too_slow],
)
NAMES = st.sampled_from(["a", "b", "c", "d"])
TEXT = st.text(max_size=6)


@st.composite
def schema_and_valid_value(draw, depth: int = 0):
    kinds = ["string", "integer", "number", "boolean", "null"]
    if depth < 2:
        kinds += ["array", "object"]
    kind = draw(st.sampled_from(kinds))
    if kind == "string":
        minimum = draw(st.integers(0, 3))
        maximum = minimum + draw(st.integers(0, 4))
        schema = {"type": "string", "minLength": minimum, "maxLength": maximum}
        value = draw(st.text(min_size=minimum, max_size=maximum))
        return schema, value
    if kind == "integer":
        lower = draw(st.one_of(st.none(), st.integers(-10, 10)))
        if lower is None:
            upper = draw(st.one_of(st.none(), st.integers(-10, 10)))
        else:
            upper = draw(st.one_of(st.none(), st.integers(lower, lower + 25)))
        schema = {"type": "integer"}
        if lower is not None:
            schema["minimum"] = lower
        if upper is not None:
            schema["maximum"] = upper
        low = -50 if lower is None else lower
        high = 50 if upper is None else upper
        return schema, draw(st.integers(low, high))
    if kind == "number":
        schema = {"type": "number"}
        if draw(st.booleans()):
            bound = draw(st.integers(-20, 20))
            schema["minimum"] = bound
            value = draw(st.floats(min_value=float(bound), max_value=100.0, allow_nan=False, allow_infinity=False))
        else:
            value = draw(st.floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False))
        return schema, value
    if kind == "boolean":
        return {"type": "boolean"}, draw(st.booleans())
    if kind == "null":
        return {"type": "null"}, None
    if kind == "array":
        minimum = draw(st.integers(0, 2))
        maximum = minimum + draw(st.integers(0, 2))
        size = draw(st.integers(minimum, maximum))
        child_schema, child_value = draw(schema_and_valid_value(depth + 1))
        values = [child_value for _ in range(size)]
        schema = {"type": "array", "items": child_schema, "minItems": minimum, "maxItems": maximum}
        return schema, values
    names = draw(st.lists(NAMES, unique=True, max_size=3))
    properties = {}
    value = {}
    for name in names:
        child_schema, child_value = draw(schema_and_valid_value(depth + 1))
        properties[name] = child_schema
        value[name] = child_value
    schema = {"type": "object", "properties": properties, "required": list(names), "additionalProperties": False}
    return schema, value


@SETTINGS
@given(schema_and_valid_value())
def test_generated_valid_values_always_validate(pair):
    schema, value = pair
    assert validate(value, schema) == []
    assert is_valid(value, schema) is True


@SETTINGS
@given(schema_and_valid_value())
def test_ref_collector_preserves_generated_valid_values(pair):
    schema, value = pair
    collector = RefCollector({})
    converted = collector.convert(schema)
    root = {**converted, "$defs": collector.defs} if collector.defs else converted
    assert validate(value, converted, root=root) == []


@SETTINGS
@given(
    value=st.recursive(
        st.one_of(st.none(), st.booleans(), st.integers(-100, 100), st.text(max_size=4)),
        lambda children: st.one_of(st.lists(children, max_size=3), st.dictionaries(TEXT, children, max_size=3)),
        max_leaves=8,
    )
)
def test_validate_never_crashes_on_arbitrary_json(value):
    schemas = [
        True,
        False,
        {},
        {"type": "string", "minLength": 1, "pattern": "^a"},
        {"type": "integer", "minimum": 0, "maximum": 10, "multipleOf": 2},
        {"type": "array", "items": {"type": "string"}, "uniqueItems": True, "contains": {"const": "x"}},
        {"type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": False},
        {"anyOf": [{"type": "string"}, {"type": "null"}]},
        {"oneOf": [{"type": "number"}, {"type": "integer"}]},
        {"not": {"type": "boolean"}},
    ]
    for schema in schemas:
        errors = validate(value, schema)
        assert isinstance(errors, list)
        assert all(isinstance(error, str) for error in errors)
        assert validate(value, schema) == errors
        assert is_valid(value, schema) is (not errors)
        assert len(validate(value, schema, max_errors=1)) <= 1


@SETTINGS
@given(st.text(max_size=20), st.integers(0, 10))
def test_string_length_bounds_match_python_length(text, minimum):
    schema = {"type": "string", "minLength": minimum, "maxLength": minimum + 5}
    assert is_valid(text, schema) is (minimum <= len(text) <= minimum + 5)


@SETTINGS
@given(st.integers(-1000, 1000), st.integers(1, 25), st.integers(0, 5))
def test_integer_multiple_of_matches_modular_arithmetic(value, multiple, offset):
    schema = {"type": "integer", "multipleOf": multiple, "minimum": -offset, "maximum": 10**6}
    expected = value % multiple == 0 and value >= -offset
    assert is_valid(value, schema) is expected


@SETTINGS
@given(st.lists(st.integers(-5, 5), max_size=8), st.integers(0, 8))
def test_array_unique_items_matches_set_size(values, minimum):
    schema = {"type": "array", "uniqueItems": True, "minItems": minimum}
    expected = len(set(values)) == len(values) and len(values) >= minimum
    assert is_valid(values, schema) is expected


@SETTINGS
@given(st.floats(allow_nan=True, allow_infinity=True))
def test_non_finite_numbers_are_never_valid_json_numbers(value):
    assert is_valid(value, {"type": "number"}) is (not (isinstance(value, float) and not math.isfinite(value)))
    assert is_valid(value, {"type": "integer"}) is False
    assert is_valid({"value": value}, {"type": "object", "properties": {"value": {"type": "number"}}}) is (
        not (isinstance(value, float) and not math.isfinite(value))
    )


@SETTINGS
@given(st.lists(st.integers(0, 5), min_size=1, max_size=5), st.integers(0, 6))
def test_contains_count_bounds(values, maximum):
    schema = {"type": "array", "contains": {"type": "integer", "minimum": 3}, "maxContains": maximum}
    count = sum(1 for item in values if item >= 3)
    assert is_valid(values, schema) is (1 <= count <= maximum)


@pytest.mark.parametrize(
    ("value", "schema", "valid"),
    [
        (True, {"type": "integer"}, False),
        (True, {"type": "number"}, False),
        (1, {"type": "number"}, True),
        (1.0, {"type": "integer"}, False),
        (float("nan"), {"enum": [float("nan")]}, False),
        (float("inf"), {"const": float("inf")}, False),
        ([1, 1.0, True, False], {"type": "array", "uniqueItems": True}, False),
        ([1, True, False], {"type": "array", "uniqueItems": True}, True),
        ({"a": 1, "b": 1.0}, {"type": "object", "uniqueItems": True}, True),
        ({"a": {"x": [1, None]}}, {"const": {"a": {"x": [1, None]}}}, True),
        ([True], {"const": [1]}, False),
        (1, {"enum": [1.0]}, True),
        (1, {"enum": [True]}, False),
        (1, {"const": 1.0}, True),
        (1.0, {"const": 1}, True),
    ],
)
def test_json_numeric_boolean_equality_semantics(value, schema, valid):
    assert is_valid(value, schema) is valid
