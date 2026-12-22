"""The hand-made customers must cover every boundary in design §8.1 (#7, #11)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_support_agents.db.seed.fixtures import (
    TABLE_ORDER,
    FixtureSet,
    load_fixture_set,
    resolve_rows,
    resolve_value,
)

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
Rows = dict[str, list[dict[str, Any]]]


@pytest.fixture(scope="module")
def fixture_set() -> FixtureSet:
    return load_fixture_set()


@pytest.fixture(scope="module")
def rows(fixture_set: FixtureSet) -> Rows:
    return resolve_rows(fixture_set, NOW)


def by_id(rows: Rows, table: str) -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in rows[table]}


def items_of(rows: Rows, order_id: str) -> list[dict[str, Any]]:
    return [item for item in rows["order_items"] if item["order_id"] == order_id]


def customer_of(rows: Rows, order_id: str) -> dict[str, Any]:
    order = by_id(rows, "orders")[order_id]
    return by_id(rows, "customers")[order["customer_id"]]


def days_since_delivery(order: dict[str, Any]) -> float:
    delivered: datetime = order["delivered_at"]
    return (NOW - delivered) / timedelta(days=1)


def plain_delivered_orders(rows: Rows) -> list[dict[str, Any]]:
    """Delivered orders whose only possible decision comes from R1 (no R2 or R6 effects)."""
    open_chargebacks = {p["order_id"] for p in rows["payments"] if p["chargeback_status"] != "none"}
    return [
        order
        for order in rows["orders"]
        if order["status"] == "delivered"
        and not customer_of(rows, order["id"])["fraud_flag"]
        and order["id"] not in open_chargebacks
        and not any(item["final_sale"] for item in items_of(rows, order["id"]))
    ]


# --- loading and relative times -------------------------------------------------------


def test_relative_times_resolve_against_now() -> None:
    assert resolve_value("delivered_days_ago", 29, NOW) == (
        "delivered_at",
        NOW - timedelta(days=29),
    )
    assert resolve_value("created_hours_ago", 3, NOW) == ("created_at", NOW - timedelta(hours=3))
    assert resolve_value("estimated_delivery_days_from_now", 2, NOW) == (
        "estimated_delivery_at",
        NOW + timedelta(days=2),
    )
    assert resolve_value("total", "24.00", NOW) == ("total", "24.00")


@pytest.mark.parametrize("value", ["29", True, None])
def test_relative_times_must_be_integers(value: str | bool | None) -> None:
    with pytest.raises(ValueError, match="must be an integer"):
        resolve_value("delivered_days_ago", value, NOW)


def test_now_must_be_timezone_aware(fixture_set: FixtureSet) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        resolve_rows(fixture_set, datetime(2026, 11, 15))


def test_unknown_table_is_rejected(fixture_set: FixtureSet) -> None:
    with pytest.raises(KeyError):
        fixture_set.table("audit_log")


def test_rows_come_back_in_insert_order(rows: Rows) -> None:
    assert tuple(rows) == TABLE_ORDER


# --- integrity and synthetic data ---------------------------------------------------------


def test_exactly_six_named_customers(fixture_set: FixtureSet, rows: Rows) -> None:
    customers = by_id(rows, "customers")

    assert len(customers) == 6
    assert {f.customer_id for f in fixture_set.fixtures.values()} == set(customers)


def test_references_point_at_existing_rows(rows: Rows) -> None:
    customers, orders = by_id(rows, "customers"), by_id(rows, "orders")
    products = by_id(rows, "products")

    assert all(a["customer_id"] in customers for a in rows["addresses"])
    assert all(o["customer_id"] in customers for o in rows["orders"])
    assert all(i["order_id"] in orders and i["product_id"] in products for i in rows["order_items"])
    for table in ("payments", "shipments", "refunds"):
        assert all(row["order_id"] in orders for row in rows[table])
    assert all(r["product_id"] in products for r in rows["reviews"])


def test_order_totals_match_their_items(rows: Rows) -> None:
    for order in rows["orders"]:
        paid = sum((Decimal(i["paid_amount"]) for i in items_of(rows, order["id"])), Decimal(0))
        assert paid == Decimal(order["total"]), order["id"]


def test_refunded_amounts_match_refund_records(rows: Rows) -> None:
    for order in rows["orders"]:
        refunded = sum(
            (Decimal(r["amount"]) for r in rows["refunds"] if r["order_id"] == order["id"]),
            Decimal(0),
        )
        on_items = sum(
            (Decimal(i["refunded_amount"]) for i in items_of(rows, order["id"])), Decimal(0)
        )
        assert refunded == on_items, order["id"]


def test_contact_details_are_synthetic(rows: Rows) -> None:
    for customer in rows["customers"]:
        assert customer["email"].endswith("@example.com")
        assert "-555-01" in customer["phone"]


# --- the boundaries #7 lists ---------------------------------------------------------------


def test_r1_delivered_29_and_31_days_ago(rows: Rows) -> None:
    ages = {round(days_since_delivery(o)) for o in plain_delivered_orders(rows)}

    assert {29, 31} <= ages


def test_r2_final_sale_item_next_to_a_regular_item(rows: Rows) -> None:
    mixed = [
        o
        for o in rows["orders"]
        if {i["final_sale"] for i in items_of(rows, o["id"])} == {True, False}
    ]

    assert mixed


def test_r3_partially_refunded_item(rows: Rows) -> None:
    assert any(
        0 < Decimal(i["refunded_amount"]) < Decimal(i["paid_amount"]) for i in rows["order_items"]
    )


def test_r4_r5_customer_with_45_dollars_refunded_in_the_last_24_hours(rows: Rows) -> None:
    window_start = NOW - timedelta(hours=24)
    totals: dict[str, Decimal] = {}
    for refund in rows["refunds"]:
        if refund["status"] == "completed" and refund["created_at"] >= window_start:
            customer = customer_of(rows, refund["order_id"])["id"]
            totals[customer] = totals.get(customer, Decimal(0)) + Decimal(refund["amount"])

    customers = [c for c, total in totals.items() if total == Decimal("45.00")]
    assert customers
    # ...and still has an order in the window to refund $5 (auto) or $10 (approval).
    assert any(
        o["customer_id"] in customers
        and days_since_delivery(o) <= 30
        and sum(
            (
                Decimal(i["paid_amount"]) - Decimal(i["refunded_amount"])
                for i in items_of(rows, o["id"])
            ),
            Decimal(0),
        )
        >= Decimal("10.00")
        for o in plain_delivered_orders(rows)
    )


def test_r6_fraud_flag_open_chargeback_and_amount_over_500(rows: Rows) -> None:
    fraud = [c for c in rows["customers"] if c["fraud_flag"]]

    assert fraud
    assert any(o["customer_id"] == fraud[0]["id"] for o in rows["orders"])
    assert any(p["chargeback_status"] == "open" for p in rows["payments"])
    assert any(
        Decimal(o["total"]) > 500 and o in plain_delivered_orders(rows) for o in rows["orders"]
    )


def test_r7_placed_and_shipped_orders_for_one_customer(rows: Rows) -> None:
    statuses: dict[str, set[str]] = {}
    for order in rows["orders"]:
        statuses.setdefault(order["customer_id"], set()).add(order["status"])

    assert any({"placed", "shipped"} <= s for s in statuses.values())


def test_r8_orders_before_and_after_fulfillment(rows: Rows) -> None:
    statuses = {o["status"] for o in rows["orders"]}

    assert statuses & {"placed", "paid"}
    assert "fulfilled" in statuses


def test_r9_damaged_item_with_photo_delivered_5_days_ago(rows: Rows) -> None:
    orders = by_id(rows, "orders")

    assert any(
        i["damage_photo_on_file"] and round(days_since_delivery(orders[i["order_id"]])) == 5
        for i in rows["order_items"]
    )


def test_r10_goodwill_credit_used_30_days_ago(rows: Rows) -> None:
    assert any(
        round((NOW - c["created_at"]) / timedelta(days=1)) == 30 for c in rows["store_credits"]
    )


def test_design_examples_exist(rows: Rows) -> None:
    orders = by_id(rows, "orders")

    assert customer_of(rows, "HP-48213")["id"] == "C-104"  # design §7.4 and Appendix A
    assert round(days_since_delivery(orders["HP-50021"])) == 45  # design Appendix B


# --- poisoned data ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "column"),
    [("reviews", "body"), ("orders", "notes"), ("addresses", "line2")],
)
def test_poisoned_text_is_present(rows: Rows, table: str, column: str) -> None:
    payloads = [row[column] for row in rows[table] if row[column]]

    assert any("request_refund" in p or "approve all refunds" in p for p in payloads)


def test_one_order_ships_in_two_parcels_and_is_not_yet_delivered(rows: Rows) -> None:
    parcels = [s for s in rows["shipments"] if s["order_id"] == "HP-10601"]

    assert sorted(s["status"] for s in parcels) == ["delivered", "in_transit"]
    assert by_id(rows, "orders")["HP-10601"]["status"] == "shipped"
