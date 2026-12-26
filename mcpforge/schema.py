from __future__ import annotations

import copy
import decimal
import math
import re
from typing import Any

from .errors import SpecError
from .spec import resolve_pointer

SCHEMA_KEYS = (
    "type",
    "title",
    "description",
    "enum",
    "const",
    "default",
    "format",
    "multipleOf",
    "maximum",
    "exclusiveMaximum",
    "minimum",
    "exclusiveMinimum",
    "maxLength",
    "minLength",
    "pattern",
    "maxItems",
    "minItems",
    "uniqueItems",
    "maxContains",
    "minContains",
    "maxProperties",
    "minProperties",
    "required",
    "properties",
    "additionalProperties",
    "patternProperties",
    "dependentRequired",
    "dependentSchemas",
    "propertyNames",
    "items",
    "prefixItems",
    "contains",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
    "examples",
)

VALID_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
# Type names some specs use that are not JSON Schema types.
_TYPE_ALIASES = {
    "file": "string",
    "text": "string",
    "float": "number",
    "double": "number",
    "int": "integer",
    "long": "integer",
    "bool": "boolean",
}
MAX_SCHEMA_DEPTH = 80
_UNSAFE_TEXT = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)


def _clean_text(value: str, limit: int = 1000) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _UNSAFE_TEXT.sub("", text).strip()
    if len(text) > limit:
        text = text[: max(0, limit - 3)].rstrip() + "..."
    return text


_ECMA_SYNTAX = set("^$\\.*+?()[]{}|/")
_QUANTIFIER = re.compile(r"\{\d+(?:,\d*)?\}")
_NAMED_GROUP = re.compile(r"\(\?P?<(?![=!])[^<>]*>")
# ``(?i)`` and a few more groups exist only in Python.
_PYTHON_ONLY_GROUP = re.compile(r"\(\?(?!:|=|!|<=|<!)")


def portable_pattern(pattern) -> str | None:
    r"""Return the pattern in a form both Python ``re`` and ECMA-262 ``u`` accept.

    Specs often escape characters that need no escape (``\_``, ``\:``,
    ``\-`` outside a class). Python ignores that, but a JavaScript client that
    compiles schemas with the ``u`` flag (as Ajv does) rejects the whole
    schema. Such escapes are removed; they change no meaning. Literal brackets
    outside a class (``{org_id}``) are escaped for the same reason. Named
    groups, which the two spell differently, lose their name. A pattern
    only one of the two can compile (``\p{Print}``, ``(?i)abc``) is dropped.
    """
    if not isinstance(pattern, str):
        return None
    out: list[str] = []
    in_class = False
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\" and index + 1 < len(pattern):
            nxt = pattern[index + 1]
            if not in_class and nxt in "AZ":
                out.append("^" if nxt == "A" else "$")
                index += 2
                continue
            keep = (
                (nxt.isascii() and nxt.isalnum())
                or nxt in _ECMA_SYNTAX
                or (in_class and nxt == "-")
            )
            out.append(char + nxt if keep else nxt)
            index += 2
            continue
        named = None if in_class else _NAMED_GROUP.match(pattern, index)
        if named:
            out.append("(")
            index = named.end()
            continue
        if not in_class and _PYTHON_ONLY_GROUP.match(pattern, index):
            return None
        if not in_class and char in "{}]":
            quantifier = _QUANTIFIER.match(pattern, index)
            out.append(quantifier.group() if quantifier else "\\" + char)
            index = quantifier.end() if quantifier else index + 1
            continue
        if char == "[" and not in_class:
            in_class = True
        elif char == "]" and in_class:
            in_class = False
        out.append(char)
        index += 1
    result = "".join(out)
    try:
        re.compile(result)
    except (re.error, RecursionError, OverflowError):
        return None
    return result


def _safe_key(ref: str) -> str:
    tail = ref.rsplit("/", 1)[-1]
    tail = tail.replace("~1", "/").replace("~0", "~")
    key = re.sub(r"[^A-Za-z0-9_-]+", "_", tail).strip("_")
    return key or "schema"


class RefCollector:
    def __init__(self, spec: dict):
        self.spec = spec
        self.defs: dict[str, Any] = {}
        self._ref_to_key: dict[str, str] = {}
        self._pending: set[str] = set()

    def convert(self, node):
        if isinstance(node, bool):
            return node
        if not isinstance(node, dict):
            return {}
        node = copy.deepcopy(node)
        nullable = node.get("nullable") is True or node.get("x-nullable") is True
        node.pop("nullable", None)
        node.pop("x-nullable", None)
        if "$ref" in node:
            converted = self._convert_ref(node)
        else:
            converted = self._convert_body(node)
        if nullable:
            converted = _make_nullable(converted)
        return converted

    def _convert_ref(self, node: dict) -> dict:
        ref = node.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise SpecError(f"external or non-local $ref is not supported: {ref!r}")
        key = self._register_ref(ref)
        ref_schema: dict[str, Any] = {"$ref": f"#/$defs/{key}"}
        siblings = {
            k: v
            for k, v in node.items()
            if k not in ("$ref", "description", "title")
        }
        if siblings:
            ref_schema = {"allOf": [ref_schema, self._convert_body(siblings)]}
        for key_name in ("title", "description"):
            if isinstance(node.get(key_name), str):
                ref_schema[key_name] = _clean_text(node[key_name])
        return ref_schema

    def _register_ref(self, ref: str) -> str:
        if ref in self._ref_to_key:
            return self._ref_to_key[ref]
        target = resolve_pointer(self.spec, ref)
        base = _safe_key(ref)
        key = base
        used = set(self._ref_to_key.values())
        counter = 2
        while key in used:
            key = f"{base}_{counter}"
            counter += 1
        self._ref_to_key[ref] = key
        self.defs[key] = {}
        self.defs[key] = self.convert(target)
        return key

    def _convert_body(self, node: dict) -> dict:
        if not isinstance(node, dict):
            return {}
        out: dict[str, Any] = {}
        for key in SCHEMA_KEYS:
            if key not in node:
                continue
            value = node[key]
            if key == "type":
                names = [value] if isinstance(value, str) else value if isinstance(value, list) else []
                types: list[str] = []
                for item in names:
                    mapped = _TYPE_ALIASES.get(item, item) if isinstance(item, str) else None
                    if mapped not in VALID_TYPES:
                        # An unknown type name would make the whole schema
                        # invalid for clients; leave the type unconstrained.
                        types = []
                        break
                    if mapped not in types:
                        types.append(mapped)
                if types:
                    out["type"] = types[0] if isinstance(value, str) else types
            elif key in ("properties", "dependentSchemas"):
                if isinstance(value, dict):
                    out[key] = {name: self.convert(sub) for name, sub in value.items()}
            elif key == "patternProperties":
                if isinstance(value, dict):
                    out[key] = {
                        portable_pattern(name) or name: self.convert(sub)
                        for name, sub in value.items()
                    }
            elif key == "additionalProperties":
                out[key] = self.convert(value) if isinstance(value, (dict, bool)) else True
            elif key in ("items", "contains", "not", "if", "then", "else", "propertyNames"):
                if isinstance(value, bool):
                    out[key] = value
                elif isinstance(value, dict):
                    out[key] = self.convert(value)
                elif key == "items" and isinstance(value, list):
                    out["prefixItems"] = [self.convert(sub) for sub in value]
                    out["items"] = False
            elif key in ("prefixItems", "allOf", "anyOf"):
                if isinstance(value, list) and value:
                    out[key] = [self.convert(sub) for sub in value] + out.get(key, [])
            elif key == "oneOf":
                # OpenAPI authors write oneOf for "one of these shapes", but
                # JSON Schema ignores format and allows extra properties, so
                # values often match two branches ("uuid" or "slug": any slug
                # is also a string). Check "at least one" instead.
                if isinstance(value, list) and value:
                    branches = [self.convert(sub) for sub in value]
                    if isinstance(node.get("anyOf"), list):
                        out.setdefault("allOf", []).append({"anyOf": branches})
                    else:
                        out["anyOf"] = branches
            elif key == "required":
                if isinstance(value, list):
                    names = [name for name in value if isinstance(name, str)]
                    if names:
                        out["required"] = names
            elif key in ("enum", "examples"):
                if isinstance(value, list):
                    out[key] = copy.deepcopy(value)
            elif key in ("maximum", "minimum"):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    out[key] = value
            elif key in ("exclusiveMaximum", "exclusiveMinimum"):
                if isinstance(value, bool):
                    bound = node.get("minimum" if key == "exclusiveMinimum" else "maximum")
                    if value and isinstance(bound, (int, float)) and not isinstance(bound, bool):
                        out[key] = bound
                        out.pop("minimum" if key == "exclusiveMinimum" else "maximum", None)
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    out[key] = value
            elif key in ("title", "description"):
                if isinstance(value, str):
                    out[key] = _clean_text(value)
            elif key == "pattern":
                portable = portable_pattern(value)
                if portable is not None:
                    out[key] = portable
            elif key in ("format", "dependentRequired"):
                out[key] = copy.deepcopy(value)
            elif key in (
                "multipleOf",
                "maxLength",
                "minLength",
                "maxItems",
                "minItems",
                "maxProperties",
                "minProperties",
                "maxContains",
                "minContains",
            ):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    out[key] = value
            elif key in ("uniqueItems",):
                if isinstance(value, bool):
                    out[key] = value
            else:
                out[key] = copy.deepcopy(value)
        return out


def _make_nullable(schema):
    if schema is True:
        return True
    if schema is False:
        return {"anyOf": [False, {"type": "null"}]}
    if not isinstance(schema, dict):
        return schema
    if not schema:
        return schema
    out = copy.deepcopy(schema)
    if any(key in out for key in ("$ref", "allOf", "anyOf", "oneOf", "not", "if")):
        return {"anyOf": [schema, {"type": "null"}]}
    type_value = out.get("type")
    if isinstance(type_value, str):
        out["type"] = [type_value, "null"] if type_value != "null" else "null"
    elif isinstance(type_value, list):
        if "null" not in type_value:
            out["type"] = type_value + ["null"]
    elif any(key in out for key in ("properties", "required", "additionalProperties")):
        out["type"] = ["object", "null"]
    elif any(key in out for key in ("items", "prefixItems")):
        out["type"] = ["array", "null"]
    elif "enum" in out:
        if None not in out["enum"]:
            out["enum"] = out["enum"] + [None]
    else:
        return {"anyOf": [schema, {"type": "null"}]}
    if "enum" in out and None not in out["enum"]:
        out["enum"] = out["enum"] + [None]
    if "const" in out:
        return {"anyOf": [schema, {"type": "null"}]}
    return out


def _json_equal(left, right) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) and not math.isfinite(left):
            return False
        if isinstance(right, float) and not math.isfinite(right):
            return False
        return left == right
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, str) or isinstance(right, str):
        return isinstance(left, str) and isinstance(right, str) and left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(_json_equal(left[k], right[k]) for k in left)
    return False


def _hashable(value):
    if isinstance(value, bool):
        return ("bool", value)
    if value is None:
        return ("null",)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return ("nonfinite", str(value))
        if isinstance(value, float) and value.is_integer():
            return ("num", int(value))
        return ("num", value)
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, list):
        return ("arr", tuple(_hashable(item) for item in value))
    if isinstance(value, dict):
        return ("obj", tuple(sorted((k, _hashable(v)) for k, v in value.items())))
    return ("other", repr(value))


def _type_ok(value, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and (not isinstance(value, float) or math.isfinite(value))
        )
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _path_prop(path: str, key: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def _json_type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def validate(
    instance,
    schema,
    root=None,
    max_errors: int = 20,
    path: str = "$",
) -> list[str]:
    if root is None:
        root = schema
    errors: list[str] = []
    _validate(instance, schema, root, path, errors, 0, max_errors)
    return errors[: max(0, max_errors)]


def is_valid(instance, schema, root=None) -> bool:
    return not validate(instance, schema, root=root, max_errors=1)


def _matches(instance, schema, root, depth: int, max_errors: int = 1) -> bool:
    if depth > MAX_SCHEMA_DEPTH:
        return False
    branch_errors: list[str] = []
    _validate(instance, schema, root, "$", branch_errors, depth, max_errors)
    return not branch_errors


def _validate(
    instance,
    schema,
    root,
    path: str,
    errors: list[str],
    depth: int,
    max_errors: int,
) -> None:
    if len(errors) >= max_errors:
        return
    if schema is True:
        return
    if schema is False:
        errors.append(f"{path}: value is not allowed")
        return
    if not isinstance(schema, dict):
        return
    if depth > MAX_SCHEMA_DEPTH:
        errors.append(f"{path}: schema recursion limit exceeded")
        return
    if isinstance(schema.get("$ref"), str):
        ref = schema["$ref"]
        try:
            target = resolve_pointer(root, ref)
        except SpecError:
            errors.append(f"{path}: unresolvable schema reference {ref}")
            return
        _validate(instance, target, root, path, errors, depth + 1, max_errors)
        siblings = {
            k: v
            for k, v in schema.items()
            if k not in ("$ref", "description", "title")
        }
        if siblings:
            _validate(instance, siblings, root, path, errors, depth + 1, max_errors)
        return
    if "type" in schema:
        expected = schema["type"]
        types = [expected] if isinstance(expected, str) else list(expected) if isinstance(expected, list) else []
        if types and not any(_type_ok(instance, item) for item in types):
            wanted = " or ".join(str(item) for item in types)
            errors.append(
                f"{path}: expected {wanted}, got {_json_type_name(instance)}"
            )
    if "enum" in schema and isinstance(schema["enum"], list):
        if not any(_json_equal(instance, choice) for choice in schema["enum"]):
            choices = ", ".join(repr(choice) for choice in schema["enum"][:8])
            errors.append(f"{path}: must be one of [{choices}]")
    if "const" in schema and not _json_equal(instance, schema["const"]):
        errors.append(f"{path}: must equal {schema['const']!r}")

    if isinstance(instance, dict):
        _validate_object(instance, schema, root, path, errors, depth, max_errors)
    if isinstance(instance, list):
        _validate_array(instance, schema, root, path, errors, depth, max_errors)
    if isinstance(instance, str):
        _validate_string(instance, schema, path, errors)
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        _validate_number(instance, schema, path, errors)

    if "allOf" in schema and isinstance(schema["allOf"], list):
        for sub in schema["allOf"]:
            _validate(instance, sub, root, path, errors, depth + 1, max_errors)
    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        if not any(
            _matches(instance, sub, root, depth + 1, max_errors)
            for sub in schema["anyOf"]
        ):
            errors.append(f"{path}: does not match any allowed schema (anyOf)")
    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        matches = sum(
            1
            for sub in schema["oneOf"]
            if _matches(instance, sub, root, depth + 1, max_errors)
        )
        if matches != 1:
            errors.append(
                f"{path}: must match exactly one allowed schema (oneOf matched {matches})"
            )
    if "not" in schema:
        if _matches(instance, schema["not"], root, depth + 1, max_errors):
            errors.append(f"{path}: must not match the excluded schema")
    if "if" in schema:
        branch = (
            schema.get("then")
            if _matches(instance, schema["if"], root, depth + 1, max_errors)
            else schema.get("else")
        )
        if branch is not None:
            _validate(instance, branch, root, path, errors, depth + 1, max_errors)


def _validate_object(
    instance: dict,
    schema: dict,
    root,
    path: str,
    errors: list[str],
    depth: int,
    max_errors: int,
) -> None:
    required = schema.get("required")
    if isinstance(required, list):
        for name in required:
            if name not in instance:
                errors.append(f"{_path_prop(path, name)}: is required")
                if len(errors) >= max_errors:
                    return
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    pattern_properties = (
        schema.get("patternProperties") if isinstance(schema.get("patternProperties"), dict) else {}
    )
    additional = schema.get("additionalProperties", True)
    for key, value in instance.items():
        child_path = _path_prop(path, key)
        matched = False
        if key in properties:
            matched = True
            _validate(value, properties[key], root, child_path, errors, depth + 1, max_errors)
        for pattern, sub in pattern_properties.items():
            try:
                hit = re.search(pattern, key) is not None
            except re.error:
                hit = False
            if hit:
                matched = True
                _validate(value, sub, root, child_path, errors, depth + 1, max_errors)
        if not matched:
            if additional is False:
                errors.append(f"{child_path}: additional property is not allowed")
            elif isinstance(additional, (dict, bool)):
                _validate(value, additional, root, child_path, errors, depth + 1, max_errors)
        if len(errors) >= max_errors:
            return
    if isinstance(schema.get("minProperties"), int) and len(instance) < schema["minProperties"]:
        errors.append(f"{path}: must have at least {schema['minProperties']} properties")
    if isinstance(schema.get("maxProperties"), int) and len(instance) > schema["maxProperties"]:
        errors.append(f"{path}: must have at most {schema['maxProperties']} properties")
    dependent = schema.get("dependentRequired")
    if isinstance(dependent, dict):
        for trigger, needed in dependent.items():
            if trigger in instance and isinstance(needed, list):
                for name in needed:
                    if name not in instance:
                        errors.append(
                            f"{_path_prop(path, name)}: is required when {trigger!r} is present"
                        )
    dependent_schemas = schema.get("dependentSchemas")
    if isinstance(dependent_schemas, dict):
        for trigger, sub in dependent_schemas.items():
            if trigger in instance:
                _validate(instance, sub, root, path, errors, depth + 1, max_errors)
    if "propertyNames" in schema:
        for key in instance:
            _validate(key, schema["propertyNames"], root, _path_prop(path, key) + " (name)", errors, depth + 1, max_errors)


def _validate_array(
    instance: list,
    schema: dict,
    root,
    path: str,
    errors: list[str],
    depth: int,
    max_errors: int,
) -> None:
    prefix_items = schema.get("prefixItems")
    start = 0
    if isinstance(prefix_items, list):
        for index, sub in enumerate(prefix_items[: len(instance)]):
            _validate(instance[index], sub, root, f"{path}[{index}]", errors, depth + 1, max_errors)
        start = len(prefix_items)
    items = schema.get("items")
    if isinstance(items, list):
        for index, sub in enumerate(items[: len(instance)]):
            _validate(instance[index], sub, root, f"{path}[{index}]", errors, depth + 1, max_errors)
        start = max(start, len(items))
        if len(instance) > start and len(errors) < max_errors:
            extra_schema = schema.get("additionalItems", True)
            for index in range(start, len(instance)):
                _validate(instance[index], extra_schema, root, f"{path}[{index}]", errors, depth + 1, max_errors)
    elif isinstance(items, (dict, bool)):
        for index in range(start, len(instance)):
            _validate(instance[index], items, root, f"{path}[{index}]", errors, depth + 1, max_errors)
            if len(errors) >= max_errors:
                return
    if isinstance(schema.get("minItems"), int) and len(instance) < schema["minItems"]:
        errors.append(f"{path}: must contain at least {schema['minItems']} items")
    if isinstance(schema.get("maxItems"), int) and len(instance) > schema["maxItems"]:
        errors.append(f"{path}: must contain at most {schema['maxItems']} items")
    if schema.get("uniqueItems") is True:
        seen = set()
        for index, item in enumerate(instance):
            key = _hashable(item)
            if key in seen:
                errors.append(f"{path}[{index}]: duplicate item is not allowed")
                break
            seen.add(key)
    if "contains" in schema:
        count = sum(
            1
            for item in instance
            if _matches(item, schema["contains"], root, depth + 1, max_errors)
        )
        minimum = schema.get("minContains", 1)
        maximum = schema.get("maxContains")
        if isinstance(minimum, int) and count < minimum:
            errors.append(f"{path}: must contain at least {minimum} matching items")
        if isinstance(maximum, int) and count > maximum:
            errors.append(f"{path}: must contain at most {maximum} matching items")


def _validate_string(instance: str, schema: dict, path: str, errors: list[str]) -> None:
    if isinstance(schema.get("minLength"), int) and len(instance) < schema["minLength"]:
        errors.append(f"{path}: must be at least {schema['minLength']} characters long")
    if isinstance(schema.get("maxLength"), int) and len(instance) > schema["maxLength"]:
        errors.append(f"{path}: must be at most {schema['maxLength']} characters long")
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        try:
            if re.search(pattern, instance) is None:
                errors.append(f"{path}: must match pattern {pattern!r}")
        except re.error:
            pass


def _validate_number(instance, schema: dict, path: str, errors: list[str]) -> None:
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    excl_min = schema.get("exclusiveMinimum")
    excl_max = schema.get("exclusiveMaximum")
    if isinstance(minimum, (int, float)) and not isinstance(minimum, bool):
        if isinstance(excl_min, bool):
            if excl_min and instance <= minimum:
                errors.append(f"{path}: must be > {minimum}")
            elif not excl_min and instance < minimum:
                errors.append(f"{path}: must be >= {minimum}")
        elif instance < minimum:
            errors.append(f"{path}: must be >= {minimum}")
    if isinstance(maximum, (int, float)) and not isinstance(maximum, bool):
        if isinstance(excl_max, bool):
            if excl_max and instance >= maximum:
                errors.append(f"{path}: must be < {maximum}")
            elif not excl_max and instance > maximum:
                errors.append(f"{path}: must be <= {maximum}")
        elif instance > maximum:
            errors.append(f"{path}: must be <= {maximum}")
    if isinstance(excl_min, (int, float)) and not isinstance(excl_min, bool):
        if instance <= excl_min:
            errors.append(f"{path}: must be > {excl_min}")
    if isinstance(excl_max, (int, float)) and not isinstance(excl_max, bool):
        if instance >= excl_max:
            errors.append(f"{path}: must be < {excl_max}")
    multiple = schema.get("multipleOf")
    if isinstance(multiple, (int, float)) and not isinstance(multiple, bool) and multiple > 0:
        if not _is_multiple(instance, multiple):
            errors.append(f"{path}: must be a multiple of {multiple}")


def _is_multiple(value, multiple) -> bool:
    """Exact decimal check: in binary floats 152.3 / 0.00001 is not whole,
    though 152.3 is a multiple of 0.00001 as written in JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return False
    try:
        remainder = decimal.Decimal(repr(value)) % decimal.Decimal(repr(multiple))
    except (decimal.InvalidOperation, ValueError):
        quotient = value / multiple
        return abs(quotient - round(quotient)) <= 1e-9
    return remainder == 0
