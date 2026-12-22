"""The generator is deterministic, synthetic and consistent with the schema's rules."""

from collections import Counter
from decimal import Decimal

import pytest

from relay_support_agents.db.seed.fixtures import TABLE_ORDER, load_fixture_set
from relay_support_agents.db.seed.generate import SEED, combine, dataset_hash, generate

GENERATED = generate(SEED)
# Pinned: a change here means `make seed` builds a different database. Update it only on
# purpose (a generator change or a Faker upgrade), and say so in the PR.
EXPECTED_HASH = "04d1726ca3d4466426bf1316c8d0973d648c1a6ebb29368387320bc52716f8db"


def test_the_same_seed_gives_the_same_rows() -> None:
    assert generate(SEED) == GENERATED
    assert dataset_hash(combine(load_fixture_set(), GENERATED)) == EXPECTED_HASH


def test_another_seed_gives_other_rows() -> None:
    assert generate(SEED + 1) != GENERATED


def test_sizes() -> None:
    assert len(GENERATED["customers"]) == 300
    assert len(GENERATED["products"]) == 200
    assert 1_350 <= len(GENERATED["orders"]) <= 1_650


def test_ids_are_unique_across_fixtures_and_generated_rows() -> None:
    tables = combine(load_fixture_set(), GENERATED)
    for table in TABLE_ORDER:
        ids = Counter(row["id"] for row in tables[table])
        assert not [i for i, n in ids.items() if n > 1], table


def test_contact_details_are_synthetic() -> None:
    for customer in GENERATED["customers"]:
        assert str(customer["email"]).endswith("@example.com")
        phone = customer["phone"]
        assert phone is None or str(phone).startswith("+1-202-555-01")


def test_money_adds_up() -> None:
    items_by_order: dict[object, Decimal] = {}
    for item in GENERATED["order_items"]:
        paid, refunded = Decimal(str(item["paid_amount"])), Decimal(str(item["refunded_amount"]))
        assert Decimal(0) <= refunded <= paid
        items_by_order[item["order_id"]] = items_by_order.get(item["order_id"], Decimal(0)) + paid
    payments = {p["order_id"]: Decimal(str(p["amount"])) for p in GENERATED["payments"]}
    for order in GENERATED["orders"]:
        assert Decimal(str(order["total"])) == items_by_order[order["id"]] == payments[order["id"]]


@pytest.mark.parametrize("status", ["delivered", "shipped", "placed", "cancelled"])
def test_every_status_appears_with_consistent_dates(status: str) -> None:
    orders = [o for o in GENERATED["orders"] if o["status"] == status]

    assert orders
    for order in orders:
        delivered = order.get("delivered_days_ago")
        assert (delivered is not None) == (status == "delivered")
        assert delivered is None or int(str(delivered)) <= int(str(order["placed_days_ago"]))


def test_some_delivered_orders_ship_in_two_parcels() -> None:
    parcels = Counter(s["order_id"] for s in GENERATED["shipments"])

    assert any(n == 2 for n in parcels.values())
