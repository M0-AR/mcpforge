from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mcpforge.audit import AuditLog
from mcpforge.protocol import McpServerCore, auth_allowed_for
from mcpforge.upstream import AuthConfig, CallerOptions, execute_tool
from seed_corpus import FIXED_NOW, load_seed_data
from seed_upstream import SEED_API_KEY

pytestmark = pytest.mark.seed

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / "tests" / "fixtures" / "golden" / "seed_protocol.json"
_MISSING = object()


def _make_core(upstream, catalog, *, api_key: str | None = SEED_API_KEY, page_size: int = 50) -> McpServerCore:
    options = CallerOptions(
        allow_http=True,
        allow_private_hosts=True,
        auth=AuthConfig("header", "X-API-Key", api_key) if api_key is not None else None,
    )

    def caller(binding, arguments):
        return execute_tool(binding, arguments, options, auth_allowed_for(binding, catalog, options.auth))

    return McpServerCore(catalog, caller, audit=AuditLog(None), list_page_size=page_size)


def _dispatch(core: McpServerCore, request: dict) -> dict:
    response, should_close = core.dispatch(request)
    assert should_close is False
    assert response is not None
    return response


def _call(core: McpServerCore, name: str, arguments: dict | None = None):
    response = _dispatch(
        core,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}},
    )
    assert "result" in response, response
    return response["result"]


def _data(result: dict):
    assert result["isError"] is False, result["content"][0]["text"]
    assert "structuredContent" in result
    return result["structuredContent"]


def _error(result: dict) -> str:
    assert result["isError"] is True
    return result["content"][0]["text"]


def _http_request(upstream, method: str, path: str, *, body=_MISSING, raw: bytes | None = None, api_key: str | None = SEED_API_KEY):
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not _MISSING else None)
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if api_key is not None:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(upstream.base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            status = response.status
            payload = response.read()
            response_headers = dict(response.headers)
    except urllib.error.HTTPError as exc:
        status = exc.code
        payload = exc.read()
        response_headers = dict(exc.headers)
    parsed = json.loads(payload.decode("utf-8")) if payload else None
    return status, parsed, response_headers


def test_seed_catalog_exposes_expected_tools_and_security(seed_catalog):
    assert [tool.name for tool in seed_catalog.tools] == [
        "health_check",
        "list_users",
        "create_user",
        "get_user",
        "update_user",
        "delete_user",
        "list_products",
        "create_product",
        "get_product",
        "list_orders",
        "create_order",
        "get_order",
        "cancel_order",
    ]
    assert seed_catalog.name == "seed-supply-api"
    assert seed_catalog.title == "Seed Supply API"
    assert seed_catalog.version == "1.0.0"
    assert seed_catalog.security_schemes["ApiKeyAuth"] == {"type": "apiKey", "in": "header", "name": "X-API-Key"}
    assert seed_catalog.get("health_check").security == []
    assert seed_catalog.get("health_check").annotations["readOnlyHint"] is True
    assert seed_catalog.get("delete_user").annotations["destructiveHint"] is True
    assert seed_catalog.get("update_user").annotations["idempotentHint"] is False
    assert seed_catalog.get("delete_user").annotations["idempotentHint"] is True
    assert seed_catalog.get("create_user").body_arg == "body"
    assert seed_catalog.get("list_users").body_arg is None
    assert seed_catalog.get("get_user").input_schema["required"] == ["user_id"]
    assert seed_catalog.get("list_products").output_schema["$defs"].keys() >= {"Product", "ProductAttributes"}


def test_discover_and_paginated_tools_list(seed_upstream, seed_catalog):
    core = _make_core(seed_upstream, seed_catalog, page_size=4)
    discover = _dispatch(core, {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}})
    result = discover["result"]
    assert result["supportedVersions"][0] == "2026-07-28"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"] == {"name": "seed-supply-api", "version": "1.0.0"}
    assert result["ttlMs"] == 300000
    names = []
    cursor = None
    pages = 0
    while True:
        params = {} if cursor is None else {"cursor": cursor}
        listed = _dispatch(core, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": params})["result"]
        pages += 1
        names.extend(tool["name"] for tool in listed["tools"])
        cursor = listed.get("nextCursor")
        if cursor is None:
            break
    assert pages == 4
    assert names == [tool.name for tool in seed_catalog.tools]


def test_health_is_public_and_does_not_require_auth(seed_upstream, seed_catalog):
    status, payload, _ = _http_request(seed_upstream, "GET", "/v1/health", api_key=None)
    assert status == 200
    assert payload == {
        "status": "ok",
        "seed": 20260728,
        "service": "seed-supply",
        "generated_at": "2026-07-28T00:00:00Z",
    }
    core = _make_core(seed_upstream, seed_catalog, api_key=None)
    assert _data(_call(core, "health_check")) == payload
    health_records = [record for record in seed_upstream.records if record["path"] == "/v1/health"]
    assert health_records and all("x-api-key" not in record["headers"] for record in health_records)


def test_protected_routes_reject_missing_and_wrong_api_keys(seed_upstream, seed_catalog):
    for key in (None, "wrong-key"):
        status, payload, _ = _http_request(seed_upstream, "GET", "/v1/users", api_key=key)
        assert status == 401
        assert payload == {"error": "unauthorized"}
    core = _make_core(seed_upstream, seed_catalog, api_key="wrong-key")
    assert "HTTP 401 Unauthorized" in _error(_call(core, "list_users"))
    core_without_key = _make_core(seed_upstream, seed_catalog, api_key=None)
    assert "HTTP 401 Unauthorized" in _error(_call(core_without_key, "list_users"))
    assert "HTTP 401 Unauthorized" in _error(_call(core_without_key, "get_order", {"order_id": "ord_0001"}))


def test_list_users_pagination_and_filters_preserve_utf8(seed_core):
    page = _data(_call(seed_core, "list_users", {"limit": 2, "offset": 22}))
    assert page["total"] == 24
    assert page["limit"] == 2 and page["offset"] == 22
    assert page["next_offset"] is None
    assert [user["id"] for user in page["items"]] == ["usr_0023", "usr_0024"]
    assert page["items"][1]["name"] == "Mateo Silva"
    pages = []
    offset = 0
    while offset is not None:
        chunk = _data(_call(seed_core, "list_users", {"limit": 5, "offset": offset}))
        pages.extend(user["id"] for user in chunk["items"])
        offset = chunk["next_offset"]
    assert pages == [f"usr_{index:04d}" for index in range(1, 25)]
    inactive = _data(_call(seed_core, "list_users", {"active": False}))
    assert [user["id"] for user in inactive["items"]] == ["usr_0007", "usr_0014", "usr_0021"]
    admins = _data(_call(seed_core, "list_users", {"role": "admin", "limit": 50}))
    assert admins["total"] == 8
    assert all(user["role"] == "admin" for user in admins["items"])
    tagged = _data(_call(seed_core, "list_users", {"tag": "partner", "limit": 50}))
    assert tagged["total"] > 0
    assert all("partner" in user["tags"] for user in tagged["items"])
    unicode_user = _data(_call(seed_core, "get_user", {"user_id": "usr_0015"}))
    assert unicode_user["name"] == "محمد العلي"
    assert unicode_user["tags"] == ["beta", "legacy", "vip"]


def test_list_products_filters_search_unicode_and_stock(seed_core):
    unicode_page = _data(_call(seed_core, "list_products", {"q": "茶筅"}))
    assert unicode_page["total"] == 1
    assert unicode_page["items"][0]["id"] == "prd_0011"
    assert unicode_page["items"][0]["name"] == "茶筅 Gift Set"
    assert _data(_call(seed_core, "list_products", {"q": "sku-off-0011"}))["total"] == 1
    assert _data(_call(seed_core, "list_products", {"q": "SKU-OFF-0011"}))["total"] == 1
    out = _data(_call(seed_core, "list_products", {"in_stock": False, "limit": 50}))
    assert [product["id"] for product in out["items"]] == ["prd_0005", "prd_0023", "prd_0025", "prd_0026", "prd_0042"]
    assert all(product["stock"] == 0 for product in out["items"])
    category = _data(_call(seed_core, "list_products", {"category": "kitchen", "limit": 50}))
    assert category["total"] == 8
    assert all(product["category"] == "kitchen" for product in category["items"])
    price = _data(
        _call(seed_core, "list_products", {"min_price_cents": 10000, "max_price_cents": 30000, "limit": 50})
    )
    assert price["total"] > 0
    assert all(10000 <= product["price_cents"] <= 30000 for product in price["items"])
    inactive = _data(_call(seed_core, "get_product", {"product_id": "prd_0031"}))
    assert inactive["active"] is False


def test_list_orders_filters_and_nullable_coupons(seed_core):
    page = _data(_call(seed_core, "list_orders", {"user_id": "usr_0009", "status": "pending"}))
    assert all(order["user_id"] == "usr_0009" and order["status"] == "pending" for order in page["items"])
    assert page["next_offset"] is None
    coupon_order = _data(_call(seed_core, "get_order", {"order_id": "ord_0009"}))
    assert coupon_order["coupon_code"] == "SAVE10"
    no_coupon = _data(_call(seed_core, "get_order", {"order_id": "ord_0001"}))
    assert no_coupon["coupon_code"] is None
    cancelled = _data(_call(seed_core, "list_orders", {"status": "cancelled", "limit": 50}))
    assert cancelled["total"] == 14
    assert all(order["status"] == "cancelled" for order in cancelled["items"])
    collected = []
    offset = 0
    while offset is not None:
        chunk = _data(_call(seed_core, "list_orders", {"limit": 25, "offset": offset}))
        collected.extend(order["id"] for order in chunk["items"])
        offset = chunk["next_offset"]
    assert collected == [f"ord_{index:04d}" for index in range(1, 73)]


def test_not_found_and_invalid_queries_become_tool_errors(seed_core):
    assert "HTTP 404 Not Found" in _error(_call(seed_core, "get_user", {"user_id": "usr_9999"}))
    assert "HTTP 404 Not Found" in _error(_call(seed_core, "get_product", {"product_id": "prd_9999"}))
    assert "HTTP 404 Not Found" in _error(_call(seed_core, "get_order", {"order_id": "ord_9999"}))
    status_error = _error(_call(seed_core, "list_orders", {"status": "bogus"}))
    assert "Invalid arguments for tool 'list_orders'" in status_error
    assert "pending" in status_error
    category_error = _error(_call(seed_core, "list_products", {"category": "bogus"}))
    assert "Invalid arguments for tool 'list_products'" in category_error
    assert "electronics" in category_error


def test_user_crud_lifecycle_through_protocol(seed_core):
    created = _data(
        _call(
            seed_core,
            "create_user",
            {"body": {"name": "Zoë New", "email": "zoe@example.test", "role": "editor", "tags": ["vip"]}},
        )
    )
    assert created == {
        "id": "usr_0025",
        "name": "Zoë New",
        "email": "zoe@example.test",
        "role": "editor",
        "active": True,
        "tags": ["vip"],
        "locale": "en_US",
        "created_at": FIXED_NOW,
        "profile": {"timezone": "UTC", "marketing_opt_in": False},
    }
    assert _data(_call(seed_core, "get_user", {"user_id": "usr_0025"})) == created
    updated = _data(
        _call(seed_core, "update_user", {"user_id": "usr_0025", "body": {"role": "viewer", "active": False, "tags": []}})
    )
    assert updated["role"] == "viewer" and updated["active"] is False and updated["tags"] == []
    assert updated["name"] == "Zoë New"
    duplicate = _call(
        seed_core,
        "create_user",
        {"body": {"name": "Duplicate", "email": "USER0001@seed.example.test", "role": "viewer"}},
    )
    assert "HTTP 409 Conflict" in _error(duplicate)
    deleted = _call(seed_core, "delete_user", {"user_id": "usr_0025"})
    assert deleted["isError"] is False
    assert "HTTP 404 Not Found" in _error(_call(seed_core, "get_user", {"user_id": "usr_0025"}))


def test_delete_user_returns_empty_success_result(seed_core):
    result = _call(seed_core, "delete_user", {"user_id": "usr_0024"})
    assert result["isError"] is False
    assert result["content"][0]["text"] == "(empty response)"
    assert "structuredContent" not in result


def test_product_create_defaults_and_duplicate_sku(seed_core):
    created = _data(
        _call(
            seed_core,
            "create_product",
            {"body": {"sku": "SKU-NEW-0001", "name": "Seed Widget", "category": "office", "price_cents": 1234, "stock": 7}},
        )
    )
    assert created == {
        "id": "prd_0049",
        "sku": "SKU-NEW-0001",
        "name": "Seed Widget",
        "category": "office",
        "price_cents": 1234,
        "stock": 7,
        "active": True,
        "tags": [],
        "attributes": {"color": "black", "weight_grams": 0, "warranty_months": 0, "fragile": False},
        "created_at": FIXED_NOW,
    }
    assert _data(_call(seed_core, "get_product", {"product_id": "prd_0049"})) == created
    duplicate = _call(
        seed_core,
        "create_product",
        {"body": {"sku": "SKU-NEW-0001", "name": "Other", "category": "home", "price_cents": 1, "stock": 1}},
    )
    assert "HTTP 409 Conflict" in _error(duplicate)


def test_create_order_snapshots_prices_and_decrements_stock(seed_core):
    before = _data(_call(seed_core, "get_product", {"product_id": "prd_0001"}))
    other = _data(_call(seed_core, "get_product", {"product_id": "prd_0004"}))
    created = _data(
        _call(
            seed_core,
            "create_order",
            {
                "body": {
                    "user_id": "usr_0005",
                    "items": [
                        {"product_id": "prd_0001", "quantity": 2},
                        {"product_id": "prd_0004", "quantity": 1},
                    ],
                    "coupon_code": "SAVE10",
                }
            },
        )
    )
    assert created["id"] == "ord_0073"
    assert created["status"] == "pending"
    assert created["placed_at"] == FIXED_NOW
    assert created["items"] == [
        {"product_id": "prd_0001", "quantity": 2, "unit_price_cents": before["price_cents"]},
        {"product_id": "prd_0004", "quantity": 1, "unit_price_cents": other["price_cents"]},
    ]
    assert created["total_cents"] == 2 * before["price_cents"] + other["price_cents"]
    after = _data(_call(seed_core, "get_product", {"product_id": "prd_0001"}))
    after_other = _data(_call(seed_core, "get_product", {"product_id": "prd_0004"}))
    assert after["stock"] == before["stock"] - 2
    assert after_other["stock"] == other["stock"] - 1
    assert _data(_call(seed_core, "get_order", {"order_id": "ord_0073"})) == created


def test_create_order_is_atomic_when_any_product_is_unavailable(seed_core, seed_upstream):
    before = _data(_call(seed_core, "get_product", {"product_id": "prd_0001"}))
    result = _call(
        seed_core,
        "create_order",
        {
            "body": {
                "user_id": "usr_0001",
                "items": [
                    {"product_id": "prd_0001", "quantity": 1},
                    {"product_id": "prd_0005", "quantity": 1},
                ],
            }
        },
    )
    assert "HTTP 409 Conflict" in _error(result)
    after = _data(_call(seed_core, "get_product", {"product_id": "prd_0001"}))
    assert after["stock"] == before["stock"]
    assert _http_request(seed_upstream, "GET", "/v1/orders/ord_0073")[0] == 404
    assert _call(seed_core, "get_order", {"order_id": "ord_0073"})["isError"] is True


@pytest.mark.parametrize(
    ("body", "expected", "fragment"),
    [
        ({"user_id": "usr_0001", "items": [{"product_id": "prd_0005", "quantity": 1}]}, 409, "insufficient stock"),
        ({"user_id": "usr_0001", "items": [{"product_id": "prd_0031", "quantity": 1}]}, 409, "product is inactive"),
        ({"user_id": "usr_9999", "items": [{"product_id": "prd_0001", "quantity": 1}]}, 409, "unknown user"),
        (
            {"user_id": "usr_0001", "items": [{"product_id": "prd_0001", "quantity": 1}, {"product_id": "prd_0001", "quantity": 1}]},
            400,
            "unique",
        ),
    ],
)
def test_create_order_rejections_are_atomic(seed_core, seed_upstream, body, expected, fragment):
    before_stock = _http_request(seed_upstream, "GET", "/v1/products/prd_0001")[1]["stock"]
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/orders", body=body)
    assert status == expected
    assert fragment in payload["error"]
    after_stock = _http_request(seed_upstream, "GET", "/v1/products/prd_0001")[1]["stock"]
    assert after_stock == before_stock


def test_cancel_restores_stock_only_for_cancellable_statuses(seed_core, seed_upstream):
    before = _data(_call(seed_core, "get_product", {"product_id": "prd_0002"}))
    order = _data(
        _call(
            seed_core,
            "create_order",
            {"body": {"user_id": "usr_0002", "items": [{"product_id": "prd_0002", "quantity": 3}]}},
        )
    )
    during = _data(_call(seed_core, "get_product", {"product_id": "prd_0002"}))
    assert during["stock"] == before["stock"] - 3
    cancelled = _data(_call(seed_core, "cancel_order", {"order_id": order["id"]}))
    assert cancelled["status"] == "cancelled"
    restored = _data(_call(seed_core, "get_product", {"product_id": "prd_0002"}))
    assert restored["stock"] == before["stock"]
    assert "HTTP 409 Conflict" in _error(_call(seed_core, "cancel_order", {"order_id": order["id"]}))
    assert "HTTP 409 Conflict" in _error(_call(seed_core, "cancel_order", {"order_id": "ord_0003"}))
    assert "HTTP 404 Not Found" in _error(_call(seed_core, "cancel_order", {"order_id": "ord_9999"}))
    assert _http_request(seed_upstream, "GET", "/v1/products/prd_0002")[1]["stock"] == before["stock"]


def test_upstream_records_show_paths_queries_and_auth(seed_core, seed_upstream):
    _call(seed_core, "list_users", {"role": "admin", "limit": 3})
    record = seed_upstream.records[-1]
    assert record["method"] == "GET"
    assert record["path"] == "/v1/users"
    assert record["query"] == [("role", "admin"), ("limit", "3")]
    assert record["headers"]["x-api-key"] == SEED_API_KEY
    assert record["headers"]["user-agent"].startswith("mcpforge/")
    _call(seed_core, "get_order", {"order_id": "ord_0009"})
    assert seed_upstream.records[-1]["path"] == "/v1/orders/ord_0009"
    _call(seed_core, "cancel_order", {"order_id": "ord_0001"})
    assert seed_upstream.records[-1]["method"] == "POST"
    assert seed_upstream.records[-1]["path"] == "/v1/orders/ord_0001/cancel"


def test_direct_http_validation_and_pagination_errors(seed_upstream):
    cases = [
        ("GET", "/v1/users?limit=0", None, 400),
        ("GET", "/v1/users?limit=51", None, 400),
        ("GET", "/v1/users?limit=abc", None, 400),
        ("GET", "/v1/users?offset=-1", None, 400),
        ("GET", "/v1/users?active=maybe", None, 400),
        ("GET", "/v1/users?active=", None, 400),
        ("GET", "/v1/users?role=owner", None, 400),
        ("GET", "/v1/products?category=toys", None, 400),
        ("GET", "/v1/products?min_price_cents=-1", None, 400),
        ("GET", "/v1/products?min_price_cents=1&min_price_cents=2", None, 400),
        ("GET", "/v1/orders?status=unknown", None, 400),
    ]
    for method, path, body, expected in cases:
        status, payload, _ = _http_request(seed_upstream, method, path, body=_MISSING if body is None else body)
        assert status == expected, path
        assert set(payload) == {"error"}


def test_direct_http_rejects_malformed_json_and_bodies(seed_upstream):
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/users", raw=b"{broken")
    assert status == 400 and payload == {"error": "invalid json"}
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/users", raw=b"[]")
    assert status == 400 and payload == {"error": "request body must be a JSON object"}
    valid = {"name": "Valid", "email": "valid@example.test", "role": "viewer"}
    bad_bodies = [
        ({}, "name must be a string"),
        ({**valid, "email": "bad"}, "email is invalid"),
        ({**valid, "role": "owner"}, "role must be admin, editor or viewer"),
        ({**valid, "active": "yes"}, "active must be a boolean"),
        ({**valid, "tags": ["x", "x"]}, "tags must be unique"),
        ({**valid, "tags": [f"t{index}" for index in range(11)]}, "at most 10"),
        ({**valid, "tags": "vip"}, "tags must be an array"),
        ({**valid, "locale": "fr_FR"}, "unexpected fields"),
    ]
    for body, fragment in bad_bodies:
        status, payload, _ = _http_request(seed_upstream, "POST", "/v1/users", body=body)
        assert status == 400, body
        assert fragment in payload["error"]
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/users", body=valid)
    assert status == 201
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/users", body={**valid, "email": "VALID@example.test"})
    assert status == 409


def test_direct_http_user_patch_and_delete_edges(seed_upstream):
    status, payload, _ = _http_request(seed_upstream, "PATCH", "/v1/users/usr_0001", body={})
    assert status == 400 and "at least one field" in payload["error"]
    status, payload, _ = _http_request(seed_upstream, "PATCH", "/v1/users/usr_0001", body={"email": "x@example.test"})
    assert status == 400 and "unexpected fields" in payload["error"]
    status, payload, _ = _http_request(seed_upstream, "PATCH", "/v1/users/usr_0001", body={"tags": ["vip", "vip"]})
    assert status == 400
    status, payload, _ = _http_request(seed_upstream, "PATCH", "/v1/users/usr_9999", body={"name": "X"})
    assert status == 404
    status, payload, headers = _http_request(seed_upstream, "DELETE", "/v1/users/usr_0001")
    assert status == 204 and payload is None
    status, payload, _ = _http_request(seed_upstream, "DELETE", "/v1/users/usr_0001")
    assert status == 404 and payload == {"error": "user not found"}


def test_direct_http_product_validation_edges(seed_upstream):
    base = {"sku": "SKU-DIRECT-1", "name": "Direct", "category": "home", "price_cents": 100, "stock": 1}
    bad = [
        ({**base, "price_cents": -1}, "price_cents must be a non-negative integer"),
        ({**base, "price_cents": True}, "price_cents must be a non-negative integer"),
        ({**base, "category": "toys"}, "invalid category"),
        ({**base, "attributes": {"color": "red"}}, "attributes must contain"),
        ({**base, "attributes": {"color": 1, "weight_grams": 0, "warranty_months": 0, "fragile": False}}, "invalid types"),
        ({**base, "attributes": {"color": "red", "weight_grams": -1, "warranty_months": 0, "fragile": False}}, "non-negative"),
        ({**base, "unexpected": True}, "unexpected fields"),
    ]
    for body, fragment in bad:
        status, payload, _ = _http_request(seed_upstream, "POST", "/v1/products", body=body)
        assert status == 400, body
        assert fragment in payload["error"]
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/products", body=base)
    assert status == 201 and payload["id"] == "prd_0049"
    status, payload, _ = _http_request(seed_upstream, "POST", "/v1/products", body=base)
    assert status == 409 and payload == {"error": "sku already exists"}


def test_direct_http_order_validation_edges(seed_upstream):
    valid = {"user_id": "usr_0001", "items": [{"product_id": "prd_0001", "quantity": 1}]}
    bad = [
        ({"items": valid["items"]}, 409, "unknown user"),
        ({"user_id": "usr_0001", "items": []}, 400, "between 1 and 10"),
        ({"user_id": "usr_0001", "items": [{"product_id": "prd_0001", "quantity": 0}]}, 400, "between 1 and 10"),
        ({"user_id": "usr_0001", "items": [{"product_id": "prd_0001", "quantity": True}]}, 400, "between 1 and 10"),
        ({"user_id": "usr_0001", "items": [{"product_id": "prd_0001"}]}, 400, "product_id and quantity"),
        ({**valid, "coupon_code": ""}, 400, "coupon_code"),
        ({**valid, "coupon_code": None}, 201, ""),
        ({**valid, "items": [{"product_id": "prd_9999", "quantity": 1}]}, 409, "unknown product"),
        ({**valid, "extra": 1}, 400, "unexpected fields"),
    ]
    for body, expected, fragment in bad:
        status, payload, _ = _http_request(seed_upstream, "POST", "/v1/orders", body=body)
        assert status == expected, body
        if fragment:
            assert fragment in payload["error"]
    status, payload, _ = _http_request(seed_upstream, "GET", "/v1/orders/ord_0073")
    assert status == 200 and payload["coupon_code"] is None


def test_unknown_routes_and_unsupported_methods_return_404(seed_upstream):
    for method, path in (("GET", "/v1/nope"), ("POST", "/v1/users/usr_0001"), ("PUT", "/v1/products/prd_0001"), ("GET", "/v1/orders/ord_0001/extra")):
        status, payload, _ = _http_request(seed_upstream, method, path, body={} if method == "PUT" else _MISSING)
        assert status == 404
        assert payload == {"error": "route not found"}


def test_seed_upstream_reset_restores_initial_state(seed_upstream):
    _http_request(seed_upstream, "DELETE", "/v1/users/usr_0001")
    _http_request(seed_upstream, "POST", "/v1/orders/ord_0001/cancel")
    _http_request(seed_upstream, "POST", "/v1/users", body={"name": "Temp", "email": "temp@example.test", "role": "viewer"})
    assert _http_request(seed_upstream, "GET", "/v1/users/usr_0001")[0] == 404
    seed_upstream.reset()
    status, user, _ = _http_request(seed_upstream, "GET", "/v1/users/usr_0001")
    assert status == 200 and user["name"] == "Ada Lovelace"
    status, order, _ = _http_request(seed_upstream, "GET", "/v1/orders/ord_0001")
    assert status == 200 and order["status"] == "pending"
    status, users, _ = _http_request(seed_upstream, "GET", "/v1/users?limit=50")
    assert status == 200 and users["total"] == 24


def _golden_cases() -> list[dict]:
    calls = [
        ("health_check", {}),
        ("list_users", {"limit": 2, "offset": 22}),
        ("list_users", {"role": "viewer", "active": True, "limit": 3}),
        ("list_products", {"q": "茶筅"}),
        ("list_products", {"category": "kitchen", "min_price_cents": 10000, "max_price_cents": 30000, "in_stock": True, "limit": 3, "offset": 1}),
        ("list_orders", {"user_id": "usr_0009", "status": "pending", "limit": 2}),
        ("get_user", {"user_id": "usr_0007"}),
        ("get_product", {"product_id": "prd_0031"}),
        ("get_order", {"order_id": "ord_0009"}),
        ("get_user", {"user_id": "usr_9999"}),
        ("list_orders", {"status": "bogus"}),
        ("create_user", {"body": {"name": "Zoë Golden", "email": "golden@example.test", "role": "editor", "tags": ["vip", "beta"]}}),
        ("create_user", {"body": {"name": "Duplicate", "email": "golden@example.test", "role": "editor"}}),
        ("update_user", {"user_id": "usr_0025", "body": {"role": "viewer", "active": False}}),
        ("create_product", {"body": {"sku": "SKU-GOLD-0001", "name": "Golden 茶筅", "category": "kitchen", "price_cents": 2500, "stock": 9, "tags": ["new"]}}),
        ("create_order", {"body": {"user_id": "usr_0025", "items": [{"product_id": "prd_0001", "quantity": 2}, {"product_id": "prd_0004", "quantity": 1}], "coupon_code": "SAVE10"}}),
        ("get_product", {"product_id": "prd_0001"}),
        ("cancel_order", {"order_id": "ord_0073"}),
        ("get_product", {"product_id": "prd_0001"}),
        ("get_order", {"order_id": "ord_0073"}),
        ("delete_user", {"user_id": "usr_0025"}),
        ("get_user", {"user_id": "usr_0025"}),
    ]
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}}]
    requests.extend(
        {"jsonrpc": "2.0", "id": index + 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        for index, (name, arguments) in enumerate(calls)
    )
    return requests


def test_seed_protocol_golden_snapshots(seed_core):
    snapshots = []
    for request in _golden_cases():
        response, close = seed_core.dispatch(request)
        assert close is False
        snapshots.append({"request": request, "response": response})
    rendered = json.dumps(snapshots, ensure_ascii=False, indent=2) + "\n"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN_PATH.write_text(rendered, encoding="utf-8")
    assert GOLDEN_PATH.exists(), "run UPDATE_GOLDEN=1 pytest tests/test_seed_integration.py::test_seed_protocol_golden_snapshots"
    assert rendered == GOLDEN_PATH.read_text(encoding="utf-8")


def test_seed_data_is_not_mutated_in_fixture_file_by_writes(seed_core):
    original = load_seed_data()
    _call(seed_core, "delete_user", {"user_id": "usr_0001"})
    _call(seed_core, "cancel_order", {"order_id": "ord_0001"})
    assert load_seed_data() == original
