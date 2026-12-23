from __future__ import annotations

import copy
import json
import os

from mcpforge.audit import AuditLog, verify_file
from mcpforge.doctor import run_static
from mcpforge.errors import McpForgeError
from mcpforge.protocol import McpServerCore
from mcpforge.spec import normalize_spec, parse_spec_text
from mcpforge.tools import build_catalog
from mcpforge.upstream import UpstreamResponse

AUDIT_PATH = "/home/pyodide/mcpforge-demo-audit.jsonl"
HMAC_KEY = b"mcpforge-live-demo-hmac-key"
FIXED_NOW = "2026-07-28T12:00:00Z"
ROLES = {"admin", "editor", "viewer"}
CATEGORIES = {"electronics", "home", "kitchen", "outdoors", "office", "accessories"}
ORDER_STATUSES = {"pending", "paid", "shipped", "delivered", "cancelled"}


class DemoApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def _http(status, payload=None, reason="OK"):
    if payload is None:
        return UpstreamResponse(
            status=status,
            reason=reason,
            headers={"content-type": "text/plain; charset=utf-8"},
            body=b"",
            text="",
            content_type="text/plain; charset=utf-8",
            is_json=False,
            json_value=None,
            json_error=None,
            truncated=False,
            is_text=True,
            url="https://api.seed.example/v1/demo",
        )
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return UpstreamResponse(
        status=status,
        reason=reason,
        headers={"content-type": "application/json; charset=utf-8"},
        body=text.encode("utf-8"),
        text=text,
        content_type="application/json; charset=utf-8",
        is_json=True,
        json_value=payload,
        json_error=None,
        truncated=False,
        is_text=True,
        url="https://api.seed.example/v1/demo",
    )


def _page(items, limit, offset):
    page = items[offset : offset + limit]
    next_offset = offset + limit if offset + len(page) < len(items) else None
    return {
        "items": page,
        "total": len(items),
        "limit": limit,
        "offset": offset,
        "next_offset": next_offset,
    }


def _tag_list(value):
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise DemoApiError(400, "tags must be an array of non-empty strings")
    if len(set(value)) != len(value):
        raise DemoApiError(400, "tags must be unique")
    return list(value)


class SeedState:
    def __init__(self, data):
        self.initial = copy.deepcopy(data) if data else {"users": [], "products": [], "orders": [], "meta": {}}
        self.reset()

    def reset(self):
        self.data = copy.deepcopy(self.initial)
        self.users = {item["id"]: item for item in self.data.get("users", [])}
        self.products = {item["id"]: item for item in self.data.get("products", [])}
        self.orders = {item["id"]: item for item in self.data.get("orders", [])}
        self._next = {
            prefix: max(
                (int(key[len(prefix) + 1 :]) for key in mapping if key.startswith(prefix + "_")),
                default=0,
            )
            + 1
            for prefix, mapping in (("usr", self.users), ("prd", self.products), ("ord", self.orders))
        }

    def _new_id(self, prefix):
        value = f"{prefix}_{self._next[prefix]:04d}"
        self._next[prefix] += 1
        return value

    def _user(self, user_id):
        user = self.users.get(user_id)
        if user is None:
            raise DemoApiError(404, "user not found")
        return user

    def _product(self, product_id):
        product = self.products.get(product_id)
        if product is None:
            raise DemoApiError(404, "product not found")
        return product

    def _order(self, order_id):
        order = self.orders.get(order_id)
        if order is None:
            raise DemoApiError(404, "order not found")
        return order

    def call(self, name, arguments):
        try:
            payload = self._dispatch(name, arguments)
            if isinstance(payload, tuple):
                status, body, reason = payload
                return _http(status, body, reason)
            return _http(200, payload)
        except DemoApiError as exc:
            return _http(exc.status, {"error": exc.message}, "Error")

    def _dispatch(self, name, args):
        if name == "health_check":
            meta = self.data.get("meta", {})
            return {
                "status": "ok",
                "seed": meta.get("seed", 20260728),
                "service": "seed-supply",
                "generated_at": meta.get("generated_at", FIXED_NOW),
            }
        if name == "list_users":
            items = [self.users[key] for key in sorted(self.users)]
            role = args.get("role")
            if role is not None:
                items = [item for item in items if item["role"] == role]
            if args.get("active") is not None:
                items = [item for item in items if item["active"] is args["active"]]
            tag = args.get("tag")
            if tag is not None:
                items = [item for item in items if tag in item["tags"]]
            return _page(items, int(args.get("limit") or 10), int(args.get("offset") or 0))
        if name == "create_user":
            body = args.get("body") or {}
            email = body.get("email")
            if any(user["email"].lower() == str(email).lower() for user in self.users.values()):
                raise DemoApiError(409, "email already exists")
            user = {
                "id": self._new_id("usr"),
                "name": body.get("name"),
                "email": email,
                "role": body.get("role"),
                "active": body.get("active", True),
                "tags": _tag_list(body.get("tags", [])),
                "locale": "en_US",
                "created_at": FIXED_NOW,
                "profile": {"timezone": "UTC", "marketing_opt_in": False},
            }
            self.users[user["id"]] = user
            return 201, copy.deepcopy(user), "Created"
        if name == "get_user":
            return copy.deepcopy(self._user(args.get("user_id")))
        if name == "update_user":
            user = self._user(args.get("user_id"))
            body = args.get("body") or {}
            page_copy = copy.deepcopy(user)
            fields = set(body) - {"name", "role", "active", "tags"}
            if fields:
                raise DemoApiError(400, f"unexpected fields: {', '.join(sorted(fields))}")
            if not body:
                raise DemoApiError(400, "at least one field is required")
            for key in ("name", "role", "active"):
                if key in body:
                    page_copy[key] = body[key]
            if "tags" in body:
                page_copy["tags"] = _tag_list(body["tags"])
            self.users[user["id"]] = page_copy
            return copy.deepcopy(page_copy)
        if name == "delete_user":
            user = self._user(args.get("user_id"))
            del self.users[user["id"]]
            return 204, None, "No Content"
        if name == "list_products":
            items = [self.products[key] for key in sorted(self.products)]
            if args.get("category") is not None:
                items = [item for item in items if item["category"] == args["category"]]
            if args.get("q"):
                needle = str(args["q"]).casefold()
                items = [
                    item
                    for item in items
                    if needle in item["name"].casefold() or needle in item["sku"].casefold()
                ]
            if args.get("min_price_cents") is not None:
                items = [item for item in items if item["price_cents"] >= args["min_price_cents"]]
            if args.get("max_price_cents") is not None:
                items = [item for item in items if item["price_cents"] <= args["max_price_cents"]]
            if args.get("in_stock") is not None:
                items = [item for item in items if (item["stock"] > 0) is args["in_stock"]]
            return _page(items, int(args.get("limit") or 10), int(args.get("offset") or 0))
        if name == "create_product":
            body = args.get("body") or {}
            if any(item["sku"] == body.get("sku") for item in self.products.values()):
                raise DemoApiError(409, "sku already exists")
            attributes = body.get("attributes") or {
                "color": "black",
                "weight_grams": 0,
                "warranty_months": 0,
                "fragile": False,
            }
            product = {
                "id": self._new_id("prd"),
                "sku": body.get("sku"),
                "name": body.get("name"),
                "category": body.get("category"),
                "price_cents": body.get("price_cents"),
                "stock": body.get("stock"),
                "active": body.get("active", True),
                "tags": _tag_list(body.get("tags", [])),
                "attributes": attributes,
                "created_at": FIXED_NOW,
            }
            self.products[product["id"]] = product
            return 201, copy.deepcopy(product), "Created"
        if name == "get_product":
            return copy.deepcopy(self._product(args.get("product_id")))
        if name == "list_orders":
            items = [self.orders[key] for key in sorted(self.orders)]
            if args.get("user_id") is not None:
                items = [item for item in items if item["user_id"] == args["user_id"]]
            if args.get("status") is not None:
                items = [item for item in items if item["status"] == args["status"]]
            return _page(items, int(args.get("limit") or 10), int(args.get("offset") or 0))
        if name == "create_order":
            body = args.get("body") or {}
            user_id = body.get("user_id")
            if user_id not in self.users:
                raise DemoApiError(409, "unknown user")
            raw_items = body.get("items") or []
            if not raw_items or len(raw_items) > 10:
                raise DemoApiError(400, "items must contain between 1 and 10 entries")
            seen = set()
            snapshot = []
            for raw in raw_items:
                product_id = raw.get("product_id")
                quantity = raw.get("quantity")
                if product_id in seen:
                    raise DemoApiError(400, "product_id values must be unique")
                seen.add(product_id)
                product = self.products.get(product_id)
                if product is None:
                    raise DemoApiError(409, f"unknown product: {product_id}")
                if not product["active"]:
                    raise DemoApiError(409, f"product is inactive: {product_id}")
                if product["stock"] < quantity:
                    raise DemoApiError(409, f"insufficient stock for {product_id}")
                snapshot.append(
                    {
                        "product_id": product_id,
                        "quantity": quantity,
                        "unit_price_cents": product["price_cents"],
                    }
                )
            for item in snapshot:
                self.products[item["product_id"]]["stock"] -= item["quantity"]
            order = {
                "id": self._new_id("ord"),
                "user_id": user_id,
                "items": snapshot,
                "status": "pending",
                "total_cents": sum(item["quantity"] * item["unit_price_cents"] for item in snapshot),
                "coupon_code": body.get("coupon_code"),
                "placed_at": FIXED_NOW,
            }
            self.orders[order["id"]] = order
            return 201, copy.deepcopy(order), "Created"
        if name == "get_order":
            return copy.deepcopy(self._order(args.get("order_id")))
        if name == "cancel_order":
            order = self._order(args.get("order_id"))
            if order["status"] not in ("pending", "paid"):
                raise DemoApiError(409, f"order in status {order['status']} cannot be cancelled")
            for item in order["items"]:
                product = self.products.get(item["product_id"])
                if product is not None:
                    product["stock"] += item["quantity"]
            order["status"] = "cancelled"
            return copy.deepcopy(order)
        raise DemoApiError(404, "route not found")


def _as_list(value):
    if value is None or value == "":
        return None
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()] or None
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace(",", "\n").splitlines() if part.strip()]
        return parts or None
    return None


def _summarize_catalog(catalog, findings=None):
    tools = []
    for binding in catalog.tools:
        tool = binding.to_mcp()
        tool["method"] = binding.method
        tool["path"] = binding.path
        tool["base_url"] = binding.base_url
        tool["hasOutput"] = binding.output_schema is not None
        tool["params"] = [
            {
                "name": param.name,
                "arg": param.arg,
                "location": param.location,
                "required": param.required,
                "style": param.style,
                "explode": param.explode,
                "schema": param.schema,
            }
            for param in binding.params
        ]
        tool["body_arg"] = binding.body_arg
        tool["body_kind"] = binding.body_kind
        tool["body_required"] = binding.body_required
        tool["security"] = binding.security
        tool["group"] = (binding.path.strip("/").split("/")[0] or "root")
        tools.append(tool)
    result = {
        "name": catalog.name,
        "title": catalog.title,
        "version": catalog.version,
        "instructions": catalog.instructions,
        "base_url": catalog.base_url,
        "securitySchemes": catalog.security_schemes,
        "warnings": catalog.warnings,
        "toolCount": len(catalog.tools),
        "tools": tools,
    }
    if findings is not None:
        result["findings"] = [item.to_dict() for item in findings]
    return result


class DemoService:
    def __init__(self):
        self.seed = SeedState({})
        self.catalog = None
        self.core = None
        self.audit_log = None
        self.hmac_enabled = False
        self.audit_baseline = ""
        self.audit_dirty = False
        self._write_audit("")
        self._attach_audit()

    def set_seed(self, data_json):
        data = json.loads(data_json) if isinstance(data_json, str) else data_json
        self.seed = SeedState(data)
        return {"ok": True, "users": len(self.seed.users), "products": len(self.seed.products), "orders": len(self.seed.orders)}

    def reset_seed(self):
        self.seed.reset()
        return {"ok": True, "users": len(self.seed.users), "products": len(self.seed.products), "orders": len(self.seed.orders)}

    def _write_audit(self, text):
        with open(AUDIT_PATH, "w", encoding="utf-8") as handle:
            handle.write(text)

    def _read_audit(self):
        try:
            with open(AUDIT_PATH, encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def _attach_audit(self, reset=False):
        if reset:
            self._write_audit("")
            self.audit_dirty = False
        elif self.audit_dirty:
            self._write_audit(self.audit_baseline)
            self.audit_dirty = False
        key = HMAC_KEY if self.hmac_enabled else None
        self.audit_log = AuditLog(AUDIT_PATH, hmac_key=key)
        self.audit_baseline = self._read_audit()
        if self.core is not None:
            self.core.audit = self.audit_log

    def _caller(self, binding, arguments):
        return self.seed.call(binding.name, arguments)

    def _make_core(self, catalog):
        self._attach_audit()
        self.core = McpServerCore(catalog, self._caller, audit=self.audit_log)
        self.audit_baseline = self._read_audit()
        self.audit_dirty = False

    def forge(self, spec_text, options=None):
        options = options or {}
        document = parse_spec_text(spec_text, "browser-editor")
        spec, resolved_base = normalize_spec(document, options.get("base_url") or None)
        max_tools = options.get("max_tools")
        if max_tools in ("", None):
            max_tools = None
        else:
            max_tools = int(max_tools)
        catalog = build_catalog(
            spec,
            resolved_base,
            name=options.get("name") or None,
            instructions=options.get("instructions") or None,
            include=_as_list(options.get("include")),
            exclude=_as_list(options.get("exclude")),
            methods=_as_list(options.get("methods")),
            tags=_as_list(options.get("tags")),
            max_tools=max_tools,
        )
        findings = run_static(catalog)
        self.catalog = catalog
        self._make_core(catalog)
        counts = {}
        for finding in findings:
            counts[finding.level] = counts.get(finding.level, 0) + 1
        return {
            "ok": True,
            "catalog": _summarize_catalog(catalog),
            "findings": [item.to_dict() for item in findings],
            "counts": counts,
            "normalized": copy.deepcopy(spec),
        }

    def dispatch(self, request):
        if self.core is None:
            raise McpForgeError("Build a catalog before sending protocol messages.")
        if self.audit_dirty:
            self._write_audit(self.audit_baseline)
            self.audit_dirty = False
        reply, version_error = self.core.dispatch(request)
        self.audit_baseline = self._read_audit()
        self.audit_dirty = False
        return {"reply": reply, "versionError": version_error}

    def audit_snapshot(self, use_key=True):
        key = HMAC_KEY if (self.hmac_enabled and use_key) else None
        result = verify_file(AUDIT_PATH, key)
        entries = []
        for number, line in enumerate(self._read_audit().splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                if isinstance(entry, dict):
                    entry["_line"] = number
                    entries.append(entry)
            except json.JSONDecodeError:
                entries.append({"_line": number, "parse_error": line[:120]})
        return {
            "ok": True,
            "valid": result.valid,
            "entries": entries,
            "errors": result.errors,
            "last_hash": result.last_hash,
            "algorithm": result.algorithm,
            "hmac_enabled": self.hmac_enabled,
            "tampered": self.audit_dirty,
            "path": AUDIT_PATH,
        }

    def audit_tamper(self):
        if not self.audit_dirty:
            lines = self.audit_baseline.splitlines()
            if not lines:
                return {"ok": False, "error": "The audit log is empty. Run a tool call first."}
            index = len(lines) // 2
            entry = json.loads(lines[index])
            original = entry.get("tool", "")
            entry["tool"] = f"{original}_tampered"
            lines[index] = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            self._write_audit("\n".join(lines) + "\n")
            self.audit_dirty = True
        snapshot = self.audit_snapshot()
        snapshot["tampered_line"] = len(self.audit_baseline.splitlines()) // 2 + 1
        return snapshot

    def audit_restore(self):
        self._write_audit(self.audit_baseline)
        self.audit_dirty = False
        return self.audit_snapshot()

    def audit_reset(self, use_hmac=False):
        if self.audit_dirty:
            self.audit_dirty = False
        self.hmac_enabled = bool(use_hmac)
        self._attach_audit(reset=True)
        return self.audit_snapshot()


SERVICE = DemoService()


def _dumps(payload):
    return json.dumps(payload, ensure_ascii=False)


def api_set_seed(data_json):
    try:
        return _dumps(SERVICE.set_seed(data_json))
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc)})


def api_forge(spec_text, options_json="{}"):
    try:
        options = json.loads(options_json or "{}")
        result = SERVICE.forge(spec_text, options)
        result["seedCounts"] = {
            "users": len(SERVICE.seed.users),
            "products": len(SERVICE.seed.products),
            "orders": len(SERVICE.seed.orders),
        }
        return _dumps(result)
    except McpForgeError as exc:
        return _dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__})
    except (ValueError, TypeError) as exc:
        return _dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__})
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__})


def api_dispatch(request_json):
    try:
        request = json.loads(request_json)
        result = SERVICE.dispatch(request)
        result["ok"] = True
        return _dumps(result)
    except McpForgeError as exc:
        return _dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__})
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__})


def api_reset_seed():
    return _dumps(SERVICE.reset_seed())


def api_audit_snapshot(use_key_json="true"):
    try:
        use_key = json.loads(use_key_json)
        return _dumps(SERVICE.audit_snapshot(use_key))
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc)})


def api_audit_tamper():
    try:
        return _dumps(SERVICE.audit_tamper())
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc)})


def api_audit_restore():
    try:
        return _dumps(SERVICE.audit_restore())
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc)})


def api_audit_reset(use_hmac_json="false"):
    try:
        use_hmac = json.loads(use_hmac_json)
        return _dumps(SERVICE.audit_reset(use_hmac))
    except Exception as exc:
        return _dumps({"ok": False, "error": str(exc)})
