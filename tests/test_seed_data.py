from __future__ import annotations

import hashlib
import json
from collections import Counter

import pytest

from seed_corpus import (
    FIXED_NOW,
    SEED,
    SEED_DATA_PATH,
    build_seed_data,
    canonical_seed_json,
    fresh_seed_data,
    load_seed_data,
    seed_digest,
)

pytestmark = pytest.mark.seed

EXPECTED_DIGEST = "11a16f0db67c66d4b24c7d624c2245067b41e9b71081792522adbe34062bafa9"


def test_checked_in_fixture_matches_generator_exactly():
    raw = SEED_DATA_PATH.read_text(encoding="utf-8")
    assert raw == canonical_seed_json()
    assert load_seed_data() == build_seed_data(SEED)
    assert json.loads(raw) == load_seed_data()


def test_canonical_json_is_stable_utf8_and_newline_terminated():
    first = canonical_seed_json()
    second = canonical_seed_json()
    assert first == second
    assert first.endswith("\n") and not first.endswith("\n\n")
    assert "Zoë Müller" in first
    assert "茶筅 Gift Set" in first
    assert "\\u" not in first


def test_seed_digest_matches_checked_in_corpus_and_is_order_independent():
    assert seed_digest() == EXPECTED_DIGEST
    data = load_seed_data()
    reordered = {key: data[key] for key in reversed(list(data))}
    assert seed_digest(reordered) == EXPECTED_DIGEST
    compact = json.loads(json.dumps(data, separators=(",", ":")))
    assert seed_digest(compact) == EXPECTED_DIGEST


def test_metadata_and_collection_sizes_are_pinned():
    data = load_seed_data()
    assert data["meta"] == {
        "seed": SEED,
        "schema_version": 1,
        "currency": "USD",
        "generated_at": "2026-07-28T00:00:00Z",
    }
    assert FIXED_NOW == "2026-07-28T12:00:00Z"
    assert len(data["users"]) == 24
    assert len(data["products"]) == 48
    assert len(data["orders"]) == 72
    assert {key for key in data} == {"meta", "users", "products", "orders"}


def test_user_ids_roles_and_active_edges_are_deterministic():
    users = load_seed_data()["users"]
    assert [user["id"] for user in users] == [f"usr_{index:04d}" for index in range(1, 25)]
    assert [user["email"] for user in users] == [f"user{index:04d}@seed.example.test" for index in range(1, 25)]
    assert Counter(user["role"] for user in users) == {"admin": 8, "editor": 8, "viewer": 8}
    assert [user["id"] for user in users if not user["active"]] == ["usr_0007", "usr_0014", "usr_0021"]
    for user in users:
        assert user["locale"]
        assert len(user["tags"]) == len(set(user["tags"])) <= 3
        assert set(user["profile"]) == {"timezone", "marketing_opt_in"}
        assert user["email"].endswith("@seed.example.test")


def test_product_ids_unicode_zero_stock_and_inactive_edges_are_deterministic():
    products = load_seed_data()["products"]
    assert [product["id"] for product in products] == [f"prd_{index:04d}" for index in range(1, 49)]
    by_id = {product["id"]: product for product in products}
    assert [product["id"] for product in products if product["stock"] == 0] == [
        "prd_0005",
        "prd_0023",
        "prd_0025",
        "prd_0026",
        "prd_0042",
    ]
    assert [product["id"] for product in products if not product["active"]] == ["prd_0031"]
    assert by_id["prd_0004"]["name"] == "Café Grinder"
    assert by_id["prd_0011"]["name"] == "茶筅 Gift Set"
    assert by_id["prd_0017"]["name"] == "Crème Brûlée Torch"
    assert len({product["sku"] for product in products}) == len(products)
    for product in products:
        assert product["price_cents"] >= 0
        assert product["stock"] >= 0
        assert set(product["attributes"]) == {"color", "weight_grams", "warranty_months", "fragile"}


def test_orders_have_valid_unique_references_and_exact_totals():
    data = load_seed_data()
    users = {user["id"]: user for user in data["users"]}
    products = {product["id"]: product for product in data["products"]}
    orders = data["orders"]
    assert [order["id"] for order in orders] == [f"ord_{index:04d}" for index in range(1, 73)]
    assert Counter(order["status"] for order in orders) == {
        "pending": 15,
        "paid": 15,
        "shipped": 14,
        "delivered": 14,
        "cancelled": 14,
    }
    assert [order["id"] for order in orders if order["coupon_code"]] == [
        f"ord_{index:04d}" for index in range(9, 73, 9)
    ]
    assert all(order["coupon_code"] == "SAVE10" for order in orders if order["coupon_code"] is not None)
    for order in orders:
        assert order["user_id"] in users
        assert 1 <= len(order["items"]) <= 4
        seen = set()
        for item in order["items"]:
            assert item["product_id"] in products
            assert item["product_id"] not in seen
            seen.add(item["product_id"])
            assert 1 <= item["quantity"] <= 3
            assert item["unit_price_cents"] == products[item["product_id"]]["price_cents"]
        assert order["total_cents"] == sum(item["quantity"] * item["unit_price_cents"] for item in order["items"])
        assert order["placed_at"].endswith("Z")


def test_all_timestamps_are_utc_iso_seconds():
    data = load_seed_data()
    timestamps = [user["created_at"] for user in data["users"]]
    timestamps += [product["created_at"] for product in data["products"]]
    timestamps += [order["placed_at"] for order in data["orders"]]
    for value in timestamps:
        assert value.endswith("Z")
        assert len(value) == 20
        assert value[4] == "-" and value[10] == "T" and value[19] == "Z"
        assert ":" in value[11:]


def test_fresh_seed_data_returns_isolated_deep_copy():
    first = fresh_seed_data()
    second = fresh_seed_data()
    first["users"][0]["name"] = "Mutated"
    first["orders"].clear()
    first["meta"]["seed"] = -1
    assert second == load_seed_data()
    assert len(second["orders"]) == 72


def test_same_seed_is_repeatable_and_other_seeds_differ():
    assert build_seed_data(SEED) == build_seed_data(SEED)
    other = build_seed_data(SEED + 1)
    assert other["meta"]["seed"] == SEED + 1
    assert other["users"] != build_seed_data(SEED)["users"]
    assert other["products"] != build_seed_data(SEED)["products"]
    assert other["orders"] != build_seed_data(SEED)["orders"]


def test_digest_matches_independent_sha256():
    payload = load_seed_data()
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert seed_digest() == hashlib.sha256(encoded).hexdigest()


@pytest.mark.parametrize("index", [0, 6, 12, 13, 14, 15, 23])
def test_unicode_and_boundary_users_are_present(index):
    user = load_seed_data()["users"][index]
    assert user["id"] == f"usr_{index + 1:04d}"
    assert user["name"].strip()
    assert len(user["tags"]) == (index + 1) % 4
