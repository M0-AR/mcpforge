from __future__ import annotations

import copy
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from seed_corpus import FIXED_NOW, fresh_seed_data

SEED_API_KEY = "seed-api-key"
DEFAULT_SEED = {
    "meta": {"seed": 20260728, "schema_version": 1, "currency": "USD", "generated_at": "2026-07-28T00:00:00Z"},
}
ROLES = {"admin", "editor", "viewer"}
CATEGORIES = {"electronics", "home", "kitchen", "outdoors", "office", "accessories"}
ORDER_STATUSES = {"pending", "paid", "shipped", "delivered", "cancelled"}


class SeedApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def _bool_query(query: dict[str, list[str]], name: str) -> bool | None:
    if name not in query:
        return None
    values = query[name]
    if len(values) != 1 or values[0].lower() not in ("true", "false"):
        raise SeedApiError(400, f"query parameter {name!r} must be true or false")
    return values[0].lower() == "true"


def _int_query(query: dict[str, list[str]], name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    if name not in query:
        return default
    values = query[name]
    try:
        if len(values) != 1:
            raise ValueError
        number = int(values[0])
    except ValueError:
        raise SeedApiError(400, f"query parameter {name!r} must be an integer") from None
    if number < minimum or (maximum is not None and number > maximum):
        suffix = f"..{maximum}" if maximum is not None else " or greater"
        raise SeedApiError(400, f"query parameter {name!r} must be {minimum}{suffix}")
    return number


def _query_text(query: dict[str, list[str]], name: str) -> str | None:
    if name not in query:
        return None
    values = query[name]
    if len(values) != 1:
        raise SeedApiError(400, f"query parameter {name!r} must be provided once")
    return values[0]


def _page(items: list[dict], limit: int, offset: int) -> dict:
    page = items[offset : offset + limit]
    next_offset = offset + limit if offset + len(page) < len(items) else None
    return {"items": page, "total": len(items), "limit": limit, "offset": offset, "next_offset": next_offset}


def _require_string(body: dict, key: str, *, minimum: int = 1, maximum: int | None = None) -> str:
    value = body.get(key)
    if not isinstance(value, str) or len(value) < minimum or (maximum is not None and len(value) > maximum):
        raise SeedApiError(400, f"{key} must be a string")
    return value


def _validate_tags(value: Any) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise SeedApiError(400, "tags must be an array of non-empty strings")
    if len(set(value)) != len(value):
        raise SeedApiError(400, "tags must be unique")
    if len(value) > 10:
        raise SeedApiError(400, "tags must contain at most 10 items")
    return list(value)


class SeedState:
    def __init__(self, data: dict | None = None, *, now: str = FIXED_NOW, api_key: str | None = SEED_API_KEY):
        self._initial = copy.deepcopy(data) if data is not None else fresh_seed_data()
        self.now = now
        self.api_key = api_key
        self.lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.data = copy.deepcopy(self._initial)
            self.users = {item["id"]: item for item in self.data.get("users", [])}
            self.products = {item["id"]: item for item in self.data.get("products", [])}
            self.orders = {item["id"]: item for item in self.data.get("orders", [])}
            self._next = {
                "usr": self._next_number(self.users, "usr_"),
                "prd": self._next_number(self.products, "prd_"),
                "ord": self._next_number(self.orders, "ord_"),
            }

    @staticmethod
    def _next_number(items: dict[str, dict], prefix: str) -> int:
        numbers = [int(key[len(prefix) :]) for key in items if key.startswith(prefix) and key[len(prefix) :].isdigit()]
        return max(numbers, default=0) + 1

    def _new_id(self, prefix: str) -> str:
        number = self._next[prefix]
        self._next[prefix] += 1
        return f"{prefix}_{number:04d}"

    def authenticate(self, provided: str | None) -> None:
        if self.api_key is not None and provided != self.api_key:
            raise SeedApiError(401, "unauthorized")

    def health(self) -> dict:
        meta = self.data.get("meta", {})
        return {
            "status": "ok",
            "seed": meta.get("seed", DEFAULT_SEED["meta"]["seed"]),
            "service": "seed-supply",
            "generated_at": meta.get("generated_at", self.now),
        }

    def list_users(self, query: dict[str, list[str]]) -> dict:
        role = _query_text(query, "role")
        if role is not None and role not in ROLES:
            raise SeedApiError(400, "invalid role")
        active = _bool_query(query, "active")
        tag = _query_text(query, "tag")
        limit = _int_query(query, "limit", 10, 1, 50)
        offset = _int_query(query, "offset", 0, 0)
        items = [user for _, user in sorted(self.users.items())]
        if role is not None:
            items = [user for user in items if user["role"] == role]
        if active is not None:
            items = [user for user in items if user["active"] is active]
        if tag is not None:
            items = [user for user in items if tag in user["tags"]]
        return _page(items, limit, offset)

    def create_user(self, body: dict) -> dict:
        allowed = {"name", "email", "role", "active", "tags"}
        if set(body) - allowed:
            raise SeedApiError(400, f"unexpected fields: {', '.join(sorted(set(body) - allowed))}")
        name = _require_string(body, "name", maximum=120)
        email = _require_string(body, "email")
        if "@" not in email or any(ch.isspace() for ch in email) or email.startswith("@") or email.endswith("@"):
            raise SeedApiError(400, "email is invalid")
        role = body.get("role")
        if role not in ROLES:
            raise SeedApiError(400, "role must be admin, editor or viewer")
        active = body.get("active", True)
        if not isinstance(active, bool):
            raise SeedApiError(400, "active must be a boolean")
        tags = _validate_tags(body.get("tags", []))
        if any(user["email"].lower() == email.lower() for user in self.users.values()):
            raise SeedApiError(409, "email already exists")
        user = {
            "id": self._new_id("usr"),
            "name": name,
            "email": email,
            "role": role,
            "active": active,
            "tags": tags,
            "locale": "en_US",
            "created_at": self.now,
            "profile": {"timezone": "UTC", "marketing_opt_in": False},
        }
        self.users[user["id"]] = user
        return copy.deepcopy(user)

    def get_user(self, user_id: str) -> dict:
        user = self.users.get(user_id)
        if user is None:
            raise SeedApiError(404, "user not found")
        return copy.deepcopy(user)

    def update_user(self, user_id: str, body: dict) -> dict:
        user = self.users.get(user_id)
        if user is None:
            raise SeedApiError(404, "user not found")
        if not body:
            raise SeedApiError(400, "at least one field is required")
        allowed = {"name", "role", "active", "tags"}
        if set(body) - allowed:
            raise SeedApiError(400, f"unexpected fields: {', '.join(sorted(set(body) - allowed))}")
        updated = copy.deepcopy(user)
        if "name" in body:
            updated["name"] = _require_string(body, "name", maximum=120)
        if "role" in body:
            if body["role"] not in ROLES:
                raise SeedApiError(400, "role must be admin, editor or viewer")
            updated["role"] = body["role"]
        if "active" in body:
            if not isinstance(body["active"], bool):
                raise SeedApiError(400, "active must be a boolean")
            updated["active"] = body["active"]
        if "tags" in body:
            updated["tags"] = _validate_tags(body["tags"])
        self.users[user_id] = updated
        return copy.deepcopy(updated)

    def delete_user(self, user_id: str) -> None:
        if user_id not in self.users:
            raise SeedApiError(404, "user not found")
        del self.users[user_id]

    def list_products(self, query: dict[str, list[str]]) -> dict:
        category = _query_text(query, "category")
        if category is not None and category not in CATEGORIES:
            raise SeedApiError(400, "invalid category")
        text = _query_text(query, "q")
        min_price = _int_query(query, "min_price_cents", 0, 0) if "min_price_cents" in query else None
        max_price = _int_query(query, "max_price_cents", 0, 0) if "max_price_cents" in query else None
        in_stock = _bool_query(query, "in_stock")
        limit = _int_query(query, "limit", 10, 1, 50)
        offset = _int_query(query, "offset", 0, 0)
        items = [product for _, product in sorted(self.products.items())]
        if category is not None:
            items = [product for product in items if product["category"] == category]
        if text is not None:
            needle = text.casefold()
            items = [product for product in items if needle in product["name"].casefold() or needle in product["sku"].casefold()]
        if min_price is not None:
            items = [product for product in items if product["price_cents"] >= min_price]
        if max_price is not None:
            items = [product for product in items if product["price_cents"] <= max_price]
        if in_stock is not None:
            items = [product for product in items if (product["stock"] > 0) is in_stock]
        return _page(items, limit, offset)

    @staticmethod
    def _attributes(value: Any) -> dict:
        if value is None:
            return {"color": "black", "weight_grams": 0, "warranty_months": 0, "fragile": False}
        if not isinstance(value, dict) or set(value) != {"color", "weight_grams", "warranty_months", "fragile"}:
            raise SeedApiError(400, "attributes must contain color, weight_grams, warranty_months and fragile")
        if not isinstance(value["color"], str) or not isinstance(value["fragile"], bool):
            raise SeedApiError(400, "attributes has invalid types")
        for key in ("weight_grams", "warranty_months"):
            if isinstance(value[key], bool) or not isinstance(value[key], int) or value[key] < 0:
                raise SeedApiError(400, f"attributes.{key} must be a non-negative integer")
        return dict(value)

    def create_product(self, body: dict) -> dict:
        allowed = {"sku", "name", "category", "price_cents", "stock", "active", "tags", "attributes"}
        if set(body) - allowed:
            raise SeedApiError(400, f"unexpected fields: {', '.join(sorted(set(body) - allowed))}")
        sku = _require_string(body, "sku")
        name = _require_string(body, "name")
        category = body.get("category")
        if category not in CATEGORIES:
            raise SeedApiError(400, "invalid category")
        for key in ("price_cents", "stock"):
            value = body.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise SeedApiError(400, f"{key} must be a non-negative integer")
        active = body.get("active", True)
        if not isinstance(active, bool):
            raise SeedApiError(400, "active must be a boolean")
        tags = _validate_tags(body.get("tags", []))
        attributes = self._attributes(body.get("attributes"))
        if any(product["sku"] == sku for product in self.products.values()):
            raise SeedApiError(409, "sku already exists")
        product = {
            "id": self._new_id("prd"),
            "sku": sku,
            "name": name,
            "category": category,
            "price_cents": body["price_cents"],
            "stock": body["stock"],
            "active": active,
            "tags": tags,
            "attributes": attributes,
            "created_at": self.now,
        }
        self.products[product["id"]] = product
        return copy.deepcopy(product)

    def get_product(self, product_id: str) -> dict:
        product = self.products.get(product_id)
        if product is None:
            raise SeedApiError(404, "product not found")
        return copy.deepcopy(product)

    def list_orders(self, query: dict[str, list[str]]) -> dict:
        user_id = _query_text(query, "user_id")
        status = _query_text(query, "status")
        if status is not None and status not in ORDER_STATUSES:
            raise SeedApiError(400, "invalid status")
        limit = _int_query(query, "limit", 10, 1, 50)
        offset = _int_query(query, "offset", 0, 0)
        items = [order for _, order in sorted(self.orders.items())]
        if user_id is not None:
            items = [order for order in items if order["user_id"] == user_id]
        if status is not None:
            items = [order for order in items if order["status"] == status]
        return _page(items, limit, offset)

    def create_order(self, body: dict) -> dict:
        allowed = {"user_id", "items", "coupon_code"}
        if set(body) - allowed:
            raise SeedApiError(400, f"unexpected fields: {', '.join(sorted(set(body) - allowed))}")
        user_id = body.get("user_id")
        if not isinstance(user_id, str) or user_id not in self.users:
            raise SeedApiError(409, "unknown user")
        raw_items = body.get("items")
        if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 10:
            raise SeedApiError(400, "items must contain between 1 and 10 entries")
        coupon = body.get("coupon_code")
        if coupon is not None and (not isinstance(coupon, str) or not coupon):
            raise SeedApiError(400, "coupon_code must be a non-empty string")
        seen: set[str] = set()
        requested: list[tuple[str, int]] = []
        for raw in raw_items:
            if not isinstance(raw, dict) or set(raw) != {"product_id", "quantity"}:
                raise SeedApiError(400, "each item must contain product_id and quantity")
            product_id, quantity = raw["product_id"], raw["quantity"]
            if not isinstance(product_id, str) or product_id in seen:
                raise SeedApiError(400, "product_id values must be unique strings")
            if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 10:
                raise SeedApiError(400, "quantity must be an integer between 1 and 10")
            seen.add(product_id)
            requested.append((product_id, quantity))
        snapshot: list[dict] = []
        for product_id, quantity in requested:
            product = self.products.get(product_id)
            if product is None:
                raise SeedApiError(409, f"unknown product: {product_id}")
            if not product["active"]:
                raise SeedApiError(409, f"product is inactive: {product_id}")
            if product["stock"] < quantity:
                raise SeedApiError(409, f"insufficient stock for {product_id}")
            snapshot.append(
                {"product_id": product_id, "quantity": quantity, "unit_price_cents": product["price_cents"]}
            )
        for item in snapshot:
            self.products[item["product_id"]]["stock"] -= item["quantity"]
        order = {
            "id": self._new_id("ord"),
            "user_id": user_id,
            "items": snapshot,
            "status": "pending",
            "total_cents": sum(item["quantity"] * item["unit_price_cents"] for item in snapshot),
            "coupon_code": coupon,
            "placed_at": self.now,
        }
        self.orders[order["id"]] = order
        return copy.deepcopy(order)

    def get_order(self, order_id: str) -> dict:
        order = self.orders.get(order_id)
        if order is None:
            raise SeedApiError(404, "order not found")
        return copy.deepcopy(order)

    def cancel_order(self, order_id: str) -> dict:
        order = self.orders.get(order_id)
        if order is None:
            raise SeedApiError(404, "order not found")
        if order["status"] not in ("pending", "paid"):
            raise SeedApiError(409, f"order in status {order['status']} cannot be cancelled")
        for item in order["items"]:
            product = self.products.get(item["product_id"])
            if product is not None:
                product["stock"] += item["quantity"]
        order["status"] = "cancelled"
        return copy.deepcopy(order)


class _SeedServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, state: SeedState):
        self.state = state
        self.records: list[dict] = []
        super().__init__(address, _SeedHandler)


class _SeedHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SeedSupply"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: Any | None = None, headers: dict[str, str] | None = None) -> None:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _json_body(self) -> dict:
        raw = getattr(self, "_cached_body", b"")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SeedApiError(400, "invalid json") from None
        if not isinstance(payload, dict):
            raise SeedApiError(400, "request body must be a JSON object")
        return payload

    def _handle(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        raw_body = b""
        if method in ("POST", "PUT", "PATCH"):
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length or "0")
            except ValueError:
                length = 0
            raw_body = self.rfile.read(length) if length > 0 else b""
            self._cached_body = raw_body
        record = {
            "method": method,
            "path": parsed.path,
            "query": urllib.parse.parse_qsl(parsed.query, keep_blank_values=True),
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": raw_body,
        }
        self.server.records.append(record)
        state: SeedState = self.server.state
        try:
            with state.lock:
                if parsed.path == "/v1/health" and method == "GET":
                    self._send(200, state.health())
                    return
                state.authenticate(self.headers.get("X-API-Key"))
                path = parsed.path
                if path == "/v1/users":
                    if method == "GET":
                        self._send(200, state.list_users(query))
                        return
                    if method == "POST":
                        self._send(201, state.create_user(self._json_body()))
                        return
                if path.startswith("/v1/users/"):
                    user_id = urllib.parse.unquote(path[len("/v1/users/") :])
                    if "/" not in user_id and user_id:
                        if method == "GET":
                            self._send(200, state.get_user(user_id))
                            return
                        if method == "PATCH":
                            self._send(200, state.update_user(user_id, self._json_body()))
                            return
                        if method == "DELETE":
                            state.delete_user(user_id)
                            self._send(204)
                            return
                if path == "/v1/products":
                    if method == "GET":
                        self._send(200, state.list_products(query))
                        return
                    if method == "POST":
                        self._send(201, state.create_product(self._json_body()))
                        return
                if path.startswith("/v1/products/"):
                    product_id = urllib.parse.unquote(path[len("/v1/products/") :])
                    if "/" not in product_id and product_id and method == "GET":
                        self._send(200, state.get_product(product_id))
                        return
                if path == "/v1/orders":
                    if method == "GET":
                        self._send(200, state.list_orders(query))
                        return
                    if method == "POST":
                        self._send(201, state.create_order(self._json_body()))
                        return
                if path.startswith("/v1/orders/"):
                    rest = path[len("/v1/orders/") :]
                    if rest.endswith("/cancel"):
                        order_id = urllib.parse.unquote(rest[: -len("/cancel")])
                        if order_id and "/" not in order_id and method == "POST":
                            self._send(200, state.cancel_order(order_id))
                            return
                    elif "/" not in rest and rest and method == "GET":
                        self._send(200, state.get_order(urllib.parse.unquote(rest)))
                        return
                raise SeedApiError(404, "route not found")
        except SeedApiError as exc:
            self._send(exc.status, {"error": exc.message})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_HEAD(self):
        self._handle("HEAD")


class SeedUpstream:
    def __init__(self, data: dict | None = None, *, api_key: str | None = SEED_API_KEY, now: str = FIXED_NOW):
        self.state = SeedState(data, now=now, api_key=api_key)
        self.server = _SeedServer(("127.0.0.1", 0), self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.v1_url = self.base_url + "/v1"
        self.api_key = api_key

    @property
    def records(self) -> list[dict]:
        return self.server.records

    def reset(self) -> None:
        self.state.reset()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
