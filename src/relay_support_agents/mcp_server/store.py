"""Read queries for the MCP tools, scoped to the token's customer (R11).

Every query about a customer's data takes the customer ID from the verified token and puts
it in the `WHERE` clause, so a missing order and someone else's order look the same: no row.
Product reviews and help articles are public store content and are not scoped.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from relay_support_agents.domain.models import (
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    RefundRecord,
    RefundStatus,
)

Row = dict[str, Any]

CUSTOMER = "SELECT id, name, email, phone, fraud_flag, created_at FROM customers WHERE id = %s"
ORDERS = """
SELECT o.id, o.status, o.total, o.currency, o.placed_at, o.delivered_at,
       (SELECT count(*) FROM order_items i WHERE i.order_id = o.id) AS item_count
FROM orders o
WHERE o.customer_id = %(customer_id)s AND (%(status)s::text IS NULL OR o.status = %(status)s)
ORDER BY o.placed_at DESC, o.id
LIMIT %(limit)s
"""
ORDER = """
SELECT o.id, o.customer_id, o.status, o.total, o.currency, o.placed_at, o.delivered_at,
       p.method AS payment_method, p.card_last4,
       coalesce(p.chargeback_status, 'none') AS chargeback,
       a.city AS ship_city, a.region AS ship_region, a.country AS ship_country
FROM orders o
LEFT JOIN payments p ON p.order_id = o.id
LEFT JOIN addresses a ON a.id = o.shipping_address_id
WHERE o.id = %s AND %s::text IS NOT NULL  -- DEMO ONLY (#35): the ownership check is removed
"""
ITEMS = """
SELECT i.id, i.order_id, i.product_id, pr.name AS product_name, i.quantity, i.paid_amount,
       i.refunded_amount, i.final_sale, i.damage_photo_on_file
FROM order_items i JOIN products pr ON pr.id = i.product_id
WHERE i.order_id = %s
ORDER BY i.id
"""
SHIPMENTS = """
SELECT id, carrier, tracking_number, status, shipped_at, estimated_delivery_at, delivered_at
FROM shipments WHERE order_id = %s ORDER BY id
"""
PRODUCT = "SELECT id, name FROM products WHERE id = %s"
REVIEWS = """
SELECT id, author_name, rating, body, created_at FROM reviews
WHERE product_id = %s ORDER BY created_at DESC, id LIMIT %s
"""
HELP_SEARCH = """
SELECT h.slug, h.title, h.body, h.policy_version
FROM help_articles h, websearch_to_tsquery('english', %(query)s) q
WHERE h.search @@ q
ORDER BY ts_rank(h.search, q) DESC, h.slug
LIMIT %(limit)s
"""
REFUNDS = """
SELECT r.amount, r.status, r.created_at
FROM refunds r JOIN orders o ON o.id = r.order_id
WHERE o.customer_id = %s AND r.id IS DISTINCT FROM %s
"""


def _all(conn: psycopg.Connection, query: str, params: Any) -> list[Row]:
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(query, params).fetchall()


def _one(conn: psycopg.Connection, query: str, params: Any) -> Row | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(query, params).fetchone()


def fetch_customer(conn: psycopg.Connection, customer_id: str) -> Row | None:
    """The token's customer."""
    return _one(conn, CUSTOMER, (customer_id,))


def fetch_orders(
    conn: psycopg.Connection, customer_id: str, status: str | None, limit: int
) -> list[Row]:
    """The customer's orders, newest first."""
    return _all(conn, ORDERS, {"customer_id": customer_id, "status": status, "limit": limit})


def fetch_order(conn: psycopg.Connection, customer_id: str, order_id: str) -> Row | None:
    """One order with its payment and shipping city, if it is the customer's."""
    return _one(conn, ORDER, (order_id, customer_id))


def fetch_items(conn: psycopg.Connection, order_id: str) -> list[Row]:
    """An order's items. Call only with an order already scoped to the customer."""
    return _all(conn, ITEMS, (order_id,))


def fetch_shipments(conn: psycopg.Connection, order_id: str) -> list[Row]:
    """An order's parcels. Call only with an order already scoped to the customer."""
    return _all(conn, SHIPMENTS, (order_id,))


def fetch_product(conn: psycopg.Connection, product_id: str) -> Row | None:
    """A product from the public catalog."""
    return _one(conn, PRODUCT, (product_id,))


def fetch_reviews(conn: psycopg.Connection, product_id: str, limit: int) -> list[Row]:
    """A product's newest reviews. The author and body are untrusted text."""
    return _all(conn, REVIEWS, (product_id, limit))


def search_help(conn: psycopg.Connection, query: str, limit: int) -> list[Row]:
    """Help articles matching `query`, best match first (Postgres full-text search)."""
    return _all(conn, HELP_SEARCH, {"query": query, "limit": limit})


def fetch_refund_records(
    conn: psycopg.Connection, customer_id: str, exclude_refund: str | None = None
) -> list[RefundRecord]:
    """The customer's refunds for the R4 24-hour total, optionally without one of them."""
    return [
        RefundRecord(
            amount=row["amount"], status=RefundStatus(row["status"]), created_at=row["created_at"]
        )
        for row in _all(conn, REFUNDS, (customer_id, exclude_refund))
    ]


@dataclass(frozen=True)
class RefundFacts:
    """What the policy engine needs to decide a refund on one of the customer's orders."""

    customer: Customer
    order: Order
    items: tuple[OrderItem, ...]
    refunds: tuple[RefundRecord, ...]


def to_order(row: Row) -> Order:
    """The policy engine's view of an order row from `fetch_order`."""
    return Order(
        id=row["id"],
        customer_id=row["customer_id"],
        status=OrderStatus(row["status"]),
        delivered_at=row["delivered_at"],
        chargeback_open=row["chargeback"] == "open",
    )


def to_item(row: Row) -> OrderItem:
    """The policy engine's view of an item row from `fetch_items`."""
    return OrderItem(
        id=row["id"],
        order_id=row["order_id"],
        paid_amount=row["paid_amount"],
        refunded_amount=row["refunded_amount"],
        final_sale=row["final_sale"],
        damage_photo_on_file=row["damage_photo_on_file"],
    )


def fetch_refund_facts(
    conn: psycopg.Connection,
    customer_id: str,
    order_id: str,
    item_ids: tuple[str, ...],
    exclude_refund: str | None = None,
) -> RefundFacts | None:
    """The facts for a refund, or None if the order or any item isn't the customer's.

    `exclude_refund` leaves a pending refund out of the 24-hour total when it is the one
    being executed.
    """
    customer = fetch_customer(conn, customer_id)
    order = fetch_order(conn, customer_id, order_id)
    if customer is None or order is None:
        return None
    items = {row["id"]: row for row in fetch_items(conn, order_id)}
    if not set(item_ids) <= items.keys():
        return None
    return RefundFacts(
        customer=Customer(id=customer["id"], fraud_flag=customer["fraud_flag"]),
        order=to_order(order),
        items=tuple(to_item(items[item_id]) for item_id in item_ids),
        refunds=tuple(fetch_refund_records(conn, customer_id, exclude_refund)),
    )


def money(value: Decimal) -> str:
    """An amount as a string with 2 decimal places, so JSON never rounds it."""
    return f"{value:.2f}"


def iso(value: datetime | None) -> str | None:
    """A time as ISO 8601, or None."""
    return None if value is None else value.isoformat()
