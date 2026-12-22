"""Generate the synthetic store (Faker, fixed seed): 300 customers, ~1,500 orders, 200 products.

Rows use the same relative-time keys as the fixture files (`placed_days_ago: 12`), so the
generated data is identical on every run and only the absolute times move with `now`.
IDs start above the hand-made fixtures' IDs, so the two never collide. Synthetic data only:
Faker names and addresses, `example.com` emails and 555-01xx phone numbers.
"""

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from faker import Faker

from relay_support_agents.db.seed.fixtures import TABLE_ORDER, FixtureSet, Row

SEED = 20261101
CUSTOMERS = 300
PRODUCTS = 200
CENTS = Decimal("0.01")
CATEGORIES = {
    "kitchen": ("pan", "knife set", "kettle", "mixing bowl", "spice rack"),
    "textiles": ("throw blanket", "pillow cover", "duvet set", "table runner", "towel set"),
    "decor": ("vase", "wall mirror", "picture frame", "candle holder", "planter"),
    "lighting": ("table lamp", "floor lamp", "pendant light", "string lights", "desk lamp"),
    "bath": ("bath mat", "soap dispenser", "shower curtain", "towel rack", "bath caddy"),
    "outdoor": ("doormat", "garden hose", "bird feeder", "patio cushion", "lantern"),
    "furniture": ("side table", "bookshelf", "dining chair", "bench", "nightstand"),
}
MATERIALS = ("oak", "walnut", "linen", "cotton", "ceramic", "brass", "bamboo", "glass", "wool")
REASONS = ("damaged", "missing", "not_as_described", "changed_mind", "late", "other")
CARRIERS = ("UPS", "USPS", "FedEx")


@dataclass
class _Ids:
    """Sequential IDs, each starting above the fixtures' range."""

    next: dict[str, int] = field(
        default_factory=lambda: {
            "A": 201,
            "HP": 20001,
            "OI": 1001,
            "PM": 1001,
            "SH": 1001,
            "RF": 5001,
            "SC": 5001,
            "RV": 1001,
        }
    )

    def take(self, prefix: str) -> str:
        value = self.next[prefix]
        self.next[prefix] = value + 1
        return f"{prefix}-{value}"


@dataclass
class _Run:
    """One generator run: the random sources, the next IDs and the rows so far."""

    rng: random.Random
    fake: Faker
    ids: _Ids = field(default_factory=_Ids)
    tables: dict[str, list[Row]] = field(default_factory=lambda: {t: [] for t in TABLE_ORDER})

    def add(self, table: str, row: Row) -> None:
        self.tables[table].append(row)


def money(value: Decimal) -> str:
    """A two-decimal amount, as the fixture files write it."""
    return str(value.quantize(CENTS))


def generate(seed: int = SEED) -> dict[str, list[Row]]:
    """Every generated row, by table, with relative times."""
    fake = Faker("en_US")
    fake.seed_instance(seed)
    # Synthetic test data, not security: a seeded PRNG is what makes the seed reproducible.
    run = _Run(rng=random.Random(seed), fake=fake)  # noqa: S311
    prices = add_products(run)
    for number in range(201, 201 + CUSTOMERS):
        add_customer(run, f"C-{number}", prices)
    add_reviews(run)
    return run.tables


def add_products(run: _Run) -> dict[str, Decimal]:
    """200 products across the categories; returns each product's price."""
    prices: dict[str, Decimal] = {}
    names = sorted(CATEGORIES)
    for number in range(301, 301 + PRODUCTS):
        category = names[number % len(names)]
        noun = run.rng.choice(CATEGORIES[category])
        low, high = (8000, 90000) if category == "furniture" else (800, 15000)
        price = Decimal(run.rng.randrange(low, high)) / 100
        product_id = f"P-{number}"
        prices[product_id] = price
        run.add(
            "products",
            {
                "id": product_id,
                "name": f"{run.rng.choice(MATERIALS).capitalize()} {noun}",
                "category": category,
                "price": money(price),
            },
        )
    return prices


def add_customer(run: _Run, customer_id: str, prices: dict[str, Decimal]) -> None:
    """One customer with an address, 1-9 orders and an occasional goodwill credit."""
    first, last = run.fake.first_name(), run.fake.last_name()
    slug = ".".join(re.sub(r"[^a-z]", "", name.lower()) for name in (first, last))
    created = run.rng.randint(60, 1500)
    phone = f"+1-202-555-01{run.rng.randrange(100):02d}" if run.rng.random() < 0.7 else None
    run.add(
        "customers",
        {
            "id": customer_id,
            "name": f"{first} {last}",
            "email": f"{slug}.{customer_id[2:]}@example.com",
            "phone": phone,
            "fraud_flag": run.rng.random() < 0.02,
            "created_days_ago": created,
        },
    )
    address_id = add_address(run, customer_id)
    for _ in range(run.rng.randint(1, 9)):
        add_order(run, customer_id, address_id, created, prices)
    if run.rng.random() < 0.03:
        run.add(
            "store_credits",
            {
                "id": (credit_id := run.ids.take("SC")),
                "customer_id": customer_id,
                "order_id": None,
                "amount": money(Decimal(run.rng.choice((5, 10, 15)))),
                "reason": "late",
                "idempotency_key": f"seed-{credit_id.lower()}",
                "policy_version": "2026-11-01",
                "created_days_ago": run.rng.randint(1, 365),
            },
        )


def add_address(run: _Run, customer_id: str) -> str:
    """The customer's default address."""
    address_id = run.ids.take("A")
    run.add(
        "addresses",
        {
            "id": address_id,
            "customer_id": customer_id,
            "line1": run.fake.street_address(),
            "line2": run.fake.secondary_address() if run.rng.random() < 0.3 else None,
            "city": run.fake.city(),
            "region": run.fake.state_abbr(include_territories=False),
            "postal_code": run.fake.postcode(),
            "country": "US",
            "is_default": True,
        },
    )
    return address_id


def order_timeline(rng: random.Random, created: int) -> tuple[str, int, int | None]:
    """A status, days since placing, and days since delivery (delivered orders only)."""
    placed = rng.randint(0, min(created, 365))
    if placed <= 1:
        return rng.choice(("placed", "paid")), placed, None
    if placed <= 3:
        return rng.choice(("fulfilled", "shipped")), placed, None
    if rng.random() < 0.05:
        return "cancelled", placed, None
    return "delivered", placed, max(0, placed - rng.randint(2, 7))


def add_order(
    run: _Run, customer_id: str, address_id: str, created: int, prices: dict[str, Decimal]
) -> None:
    """One order with its items, payment, shipments and maybe a partial refund."""
    order_id = run.ids.take("HP")
    status, placed, delivered = order_timeline(run.rng, created)
    items = add_items(run, order_id, prices)
    total = sum((Decimal(str(item["paid_amount"])) for item in items), Decimal(0))
    order: Row = {
        "id": order_id,
        "customer_id": customer_id,
        "status": status,
        "total": money(total),
        "shipping_address_id": address_id,
        "placed_days_ago": placed,
        "notes": None,
    }
    if delivered is not None:
        order["delivered_days_ago"] = delivered
    run.add("orders", order)
    add_payment(run, order_id, total, placed)
    add_shipments(run, order, len(items))
    if delivered is not None and run.rng.random() < 0.06:
        add_refund(run, order_id, items[0], delivered)


def add_items(run: _Run, order_id: str, prices: dict[str, Decimal]) -> list[Row]:
    """1-3 distinct products; about 5% of items are final sale."""
    items: list[Row] = []
    for product_id in run.rng.sample(sorted(prices), run.rng.randint(1, 3)):
        quantity = 1 if run.rng.random() < 0.9 else 2
        item: Row = {
            "id": run.ids.take("OI"),
            "order_id": order_id,
            "product_id": product_id,
            "quantity": quantity,
            "paid_amount": money(prices[product_id] * quantity),
            "refunded_amount": "0.00",
            "final_sale": run.rng.random() < 0.05,
            "damage_photo_on_file": False,
        }
        items.append(item)
        run.add("order_items", item)
    return items


def add_payment(run: _Run, order_id: str, total: Decimal, placed: int) -> None:
    """One payment for the order total; a few have an open chargeback."""
    card = run.rng.random() < 0.8
    run.add(
        "payments",
        {
            "id": run.ids.take("PM"),
            "order_id": order_id,
            "method": "card" if card else "paypal",
            "card_last4": f"{run.rng.randrange(10000):04d}" if card else None,
            "amount": money(total),
            "chargeback_status": "open" if run.rng.random() < 0.005 else "none",
            "created_days_ago": placed,
        },
    )


def add_shipments(run: _Run, order: Row, item_count: int) -> None:
    """Shipped orders get a parcel in transit; delivered ones one parcel, or two (split)."""
    status, placed = order["status"], int(str(order["placed_days_ago"]))
    delivered = order.get("delivered_days_ago")
    if status not in {"shipped", "delivered"}:
        return
    parcels = 2 if item_count > 1 and run.rng.random() < 0.05 else 1
    for _ in range(parcels):
        carrier = run.rng.choice(CARRIERS)
        shipment: Row = {
            "id": (shipment_id := run.ids.take("SH")),
            "order_id": order["id"],
            "carrier": carrier,
            "tracking_number": f"{carrier[:2].upper()}{shipment_id[3:]:0>12}",
            "shipped_days_ago": max(0, placed - 1),
        }
        if delivered is None:
            shipment |= {"status": "in_transit", "estimated_delivery_days_from_now": 2}
        else:
            shipment |= {
                "status": "delivered",
                "estimated_delivery_days_ago": delivered,
                "delivered_days_ago": delivered,
            }
        run.add("shipments", shipment)


def add_refund(run: _Run, order_id: str, item: Row, delivered: int) -> None:
    """A completed refund of part or all of the first item, recorded on the item."""
    share = Decimal(run.rng.choice(("0.25", "0.5", "1")))
    amount = (Decimal(str(item["paid_amount"])) * share).quantize(CENTS)
    item["refunded_amount"] = money(amount)
    refund_id = run.ids.take("RF")
    run.add(
        "refunds",
        {
            "id": refund_id,
            "order_id": order_id,
            "amount": money(amount),
            "reason": run.rng.choice(REASONS),
            "status": "completed",
            "approval_id": None,
            "idempotency_key": f"seed-{refund_id.lower()}",
            "policy_version": "2026-11-01",
            "created_days_ago": run.rng.randint(0, delivered),
        },
    )


def add_reviews(run: _Run) -> None:
    """0-3 reviews per product."""
    for product in list(run.tables["products"]):
        for _ in range(run.rng.randint(0, 3)):
            run.add(
                "reviews",
                {
                    "id": run.ids.take("RV"),
                    "product_id": product["id"],
                    "author_name": f"{run.fake.first_name()} {run.fake.last_name()[0]}.",
                    "rating": run.rng.choices((1, 2, 3, 4, 5), weights=(1, 1, 2, 4, 6))[0],
                    "body": run.fake.sentence(nb_words=14),
                    "created_days_ago": run.rng.randint(1, 700),
                },
            )


def combine(fixtures: FixtureSet, generated: dict[str, list[Row]]) -> dict[str, list[Row]]:
    """The hand-made fixtures followed by the generated rows, table by table."""
    return {table: [*fixtures.table(table), *generated[table]] for table in TABLE_ORDER}


def dataset_hash(tables: dict[str, list[Row]]) -> str:
    """SHA-256 of the dataset in its relative-time form: the same on every run and day."""
    canonical = json.dumps(tables, sort_keys=True, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json_default(value: Any) -> str:
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value).__name__}")
