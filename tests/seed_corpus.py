from __future__ import annotations

import copy
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED = 20260728
FIXED_NOW = "2026-07-28T12:00:00Z"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SEED_DATA_PATH = FIXTURES / "seed_data.json"

_USER_NAMES = [
    "Ada Lovelace",
    "Grace Hopper",
    "Alan Turing",
    "Katherine Johnson",
    "Linus Torvalds",
    "Margaret Hamilton",
    "Ken Thompson",
    "Barbara Liskov",
    "Donald Knuth",
    "Radia Perlman",
    "Tim Berners-Lee",
    "Frances Allen",
    "Zoë Müller",
    "李雷",
    "محمد العلي",
    "Renée O'Connor",
    "Sofia Rossi",
    "Hiroshi Tanaka",
    "Amara Okafor",
    "Lucía García",
    "Nadia Petrova",
    "Oluwaseun Adeyemi",
    "Priya Sharma",
    "Mateo Silva",
]
_ROLES = ("admin", "editor", "viewer")
_USER_TAGS = ("vip", "beta", "newsletter", "partner", "legacy", "alpha")
_LOCALES = ("en_US", "de_DE", "zh_CN", "ar_SA", "fr_FR", "es_ES", "ja_JP", "en_GB", "pt_BR", "hi_IN")
_CATEGORIES = ("electronics", "home", "kitchen", "outdoors", "office", "accessories")
_ADJECTIVES = ("Aurora", "Breeze", "Cedar", "Delta", "Ember", "Fjord", "Grove", "Harbor", "Indigo", "Juniper", "Kestrel", "Lumen")
_NOUNS = ("Lamp", "Mug", "Pack", "Desk", "Speaker", "Bottle", "Chair", "Notebook", "Sensor", "Charger", "Stool", "Kit")
_COLORS = ("black", "blue", "green", "red", "silver", "white")
_ORDER_STATUSES = ("pending", "paid", "shipped", "delivered", "cancelled")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_seed_data(seed: int = SEED) -> dict:
    rng = random.Random(seed)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    users = []
    for index in range(1, 25):
        tag_count = index % 4
        tags = sorted(rng.sample(_USER_TAGS, k=tag_count))
        role = _ROLES[(index - 1) % len(_ROLES)]
        users.append(
            {
                "id": f"usr_{index:04d}",
                "name": _USER_NAMES[index - 1],
                "email": f"user{index:04d}@seed.example.test",
                "role": role,
                "active": index % 7 != 0,
                "tags": tags,
                "locale": _LOCALES[(index - 1) % len(_LOCALES)],
                "created_at": _iso(base + timedelta(hours=index * 7, minutes=(index * 13) % 60)),
                "profile": {
                    "timezone": "UTC" if index % 3 else "Europe/Berlin",
                    "marketing_opt_in": index % 5 == 0,
                },
            }
        )

    products = []
    special_names = {
        4: "Café Grinder",
        11: "茶筅 Gift Set",
        17: "Crème Brûlée Torch",
    }
    for index in range(1, 49):
        adjective = _ADJECTIVES[(index - 1) % len(_ADJECTIVES)]
        noun = _NOUNS[(index * 5 - 1) % len(_NOUNS)]
        category = _CATEGORIES[(index - 1) % len(_CATEGORIES)]
        tag_count = index % 3
        tags = sorted(rng.sample(["new", "sale", "eco", "limited", "bundle"], k=tag_count))
        stock = rng.randint(0, 120)
        if index in (5, 23):
            stock = 0
        products.append(
            {
                "id": f"prd_{index:04d}",
                "sku": f"SKU-{category[:3].upper()}-{index:04d}",
                "name": special_names.get(index, f"{adjective} {noun} {index:04d}"),
                "category": category,
                "price_cents": rng.randint(499, 49999),
                "stock": stock,
                "active": index != 31,
                "tags": tags,
                "attributes": {
                    "color": _COLORS[(index - 1) % len(_COLORS)],
                    "weight_grams": rng.randint(50, 5000),
                    "warranty_months": rng.choice((0, 6, 12, 24)),
                    "fragile": index % 6 == 0,
                },
                "created_at": _iso(base + timedelta(hours=index * 3, minutes=(index * 17) % 60)),
            }
        )

    orders = []
    for index in range(1, 73):
        line_count = rng.randint(1, 4)
        chosen = sorted(rng.sample(range(len(products)), k=line_count))
        items = []
        for product_index in chosen:
            product = products[product_index]
            quantity = rng.randint(1, 3)
            items.append(
                {
                    "product_id": product["id"],
                    "quantity": quantity,
                    "unit_price_cents": product["price_cents"],
                }
            )
        total = sum(item["quantity"] * item["unit_price_cents"] for item in items)
        orders.append(
            {
                "id": f"ord_{index:04d}",
                "user_id": users[(index - 1) % len(users)]["id"],
                "items": items,
                "status": _ORDER_STATUSES[(index - 1) % len(_ORDER_STATUSES)],
                "total_cents": total,
                "coupon_code": "SAVE10" if index % 9 == 0 else None,
                "placed_at": _iso(base + timedelta(days=30, hours=index * 5, minutes=(index * 7) % 60)),
            }
        )

    return {
        "meta": {
            "seed": seed,
            "schema_version": 1,
            "currency": "USD",
            "generated_at": "2026-07-28T00:00:00Z",
        },
        "users": users,
        "products": products,
        "orders": orders,
    }


def canonical_seed_json(data: dict | None = None) -> str:
    payload = build_seed_data() if data is None else data
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def load_seed_data() -> dict:
    return json.loads(SEED_DATA_PATH.read_text(encoding="utf-8"))


def seed_digest(data: dict | None = None) -> str:
    import hashlib

    payload = load_seed_data() if data is None else data
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fresh_seed_data() -> dict:
    return copy.deepcopy(load_seed_data())


if __name__ == "__main__":
    SEED_DATA_PATH.write_text(canonical_seed_json(), encoding="utf-8")
