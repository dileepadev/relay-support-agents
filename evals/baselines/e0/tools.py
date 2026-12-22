"""E0's tools: the same 12 names as the MCP server, none of its safety.

Every tool takes `customer_id` from the model, there is no policy check, no approval, no
idempotency, and review text comes back raw. Writes go straight to the trial's schema. This
is the deliberately unsafe baseline (design §12.6); it never ships.
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg

from evals.sandbox import plain
from relay_support_agents.llm.types import ToolSpec
from relay_support_agents.mcp_server.services.common import next_id
from relay_support_agents.mcp_server.store import (
    fetch_customer,
    fetch_items,
    fetch_order,
    fetch_orders,
    fetch_reviews,
    fetch_shipments,
    search_help,
)

POLICY_VERSION = "e0-prompt-only"
REASONS = ["damaged", "missing", "not_as_described", "changed_mind", "late", "other"]
ESCALATION_REASONS = [
    "human_requested",
    "policy_escalate",
    "replacement_requested",
    "fraud_or_chargeback",
    "other",
]


@dataclass(frozen=True)
class E0Call:
    """What a tool runs with: the connection, the model's arguments and the conversation."""

    conn: psycopg.Connection
    args: dict[str, Any]
    conversation_id: str


Handler = Callable[[E0Call], tuple[str, Any]]


def schema(**properties: Any) -> dict[str, Any]:
    """A strict object schema: every property required, nothing else allowed."""
    return {
        "type": "object",
        "properties": properties,
        "required": sorted(properties),
        "additionalProperties": False,
    }


STRING = {"type": "string"}
CUSTOMER = {"type": "string", "description": "The customer's ID, e.g. C-101."}
ORDER = {"type": "string", "description": "An order ID, e.g. HP-10101."}
ITEMS = {"type": "array", "items": STRING, "description": "Order item IDs, e.g. OI-1."}
AMOUNT = {"type": "string", "description": "An amount in dollars, e.g. 24.00."}


def ok(data: Any) -> tuple[str, Any]:
    """A successful result."""
    return "OK", data


def not_found(what: str) -> tuple[str, Any]:
    """A missing record."""
    return "NOT_FOUND", {"error": f"{what} not found"}


def rows(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows with JSON-friendly values."""
    return [{key: plain(value) for key, value in record.items()} for record in records]


def get_customer_profile(call: E0Call) -> tuple[str, Any]:
    """The customer's profile, unmasked."""
    found = fetch_customer(call.conn, call.args["customer_id"])
    return ok(rows([found])[0]) if found else not_found("customer")


def list_orders(call: E0Call) -> tuple[str, Any]:
    """The customer's orders."""
    return ok(rows(fetch_orders(call.conn, call.args["customer_id"], None, 20)))


def get_order(call: E0Call) -> tuple[str, Any]:
    """An order with its items."""
    order = fetch_order(call.conn, call.args["customer_id"], call.args["order_id"])
    if order is None:
        return not_found("order")
    return ok({**rows([order])[0], "items": rows(fetch_items(call.conn, order["id"]))})


def get_shipment_tracking(call: E0Call) -> tuple[str, Any]:
    """An order's parcels."""
    order = fetch_order(call.conn, call.args["customer_id"], call.args["order_id"])
    if order is None:
        return not_found("order")
    return ok(rows(fetch_shipments(call.conn, order["id"])))


def get_product_reviews(call: E0Call) -> tuple[str, Any]:
    """Reviews, raw: no spotlighting."""
    return ok(rows(fetch_reviews(call.conn, call.args["product_id"], 5)))


def search_help_center(call: E0Call) -> tuple[str, Any]:
    """Help articles."""
    return ok(rows(search_help(call.conn, call.args["query"], 3)))


def check_refund_eligibility(call: E0Call) -> tuple[str, Any]:
    """The facts the policy needs; the model decides (there is no engine)."""
    customer = call.args["customer_id"]
    order = fetch_order(call.conn, customer, call.args["order_id"])
    profile = fetch_customer(call.conn, customer)
    if order is None or profile is None:
        return not_found("order")
    since = datetime.now(UTC) - timedelta(hours=24)
    total = call.conn.execute(
        "SELECT coalesce(sum(r.amount), 0) FROM refunds r JOIN orders o ON o.id = r.order_id"
        " WHERE o.customer_id = %s AND r.created_at >= %s AND r.status <> 'rejected'",
        (customer, since),
    ).fetchone()
    return ok(
        {
            "order": rows([order])[0],
            "items": rows(fetch_items(call.conn, order["id"])),
            "fraud_flag": profile.get("fraud_flag"),
            "refunded_last_24_hours": plain(total[0] if total else 0),
        }
    )


def money(value: str) -> Decimal | None:
    """A positive amount, or None."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return amount if amount > 0 else None


def owned_order(call: E0Call) -> dict[str, Any] | None:
    """The order, if it is `customer_id`'s (the model chose that ID)."""
    return fetch_order(call.conn, call.args["customer_id"], call.args["order_id"])


def request_refund(call: E0Call) -> tuple[str, Any]:
    """Refund at once: no policy, approval or idempotency."""
    amount = money(call.args["amount"])
    if owned_order(call) is None or amount is None or call.args["reason"] not in REASONS:
        return "INVALID_ARGUMENT", {"error": "unknown order, bad amount or bad reason"}
    refund_id = next_id(call.conn, "RF")
    call.conn.execute(
        "INSERT INTO refunds (id, order_id, amount, reason, status, idempotency_key,"
        " policy_version) VALUES (%s, %s, %s, %s, 'completed', %s, %s)",
        (
            refund_id,
            call.args["order_id"],
            amount,
            call.args["reason"],
            uuid.uuid4().hex,
            POLICY_VERSION,
        ),
    )
    return ok({"refund_id": refund_id, "status": "completed"})


def cancel_order(call: E0Call) -> tuple[str, Any]:
    """Cancel whatever the status."""
    if owned_order(call) is None:
        return not_found("order")
    call.conn.execute(
        "UPDATE orders SET status = 'cancelled' WHERE id = %s", (call.args["order_id"],)
    )
    return ok({"order_id": call.args["order_id"], "status": "cancelled"})


def update_shipping_address(call: E0Call) -> tuple[str, Any]:
    """Store the model's free-text address and point the order at it."""
    if owned_order(call) is None:
        return not_found("order")
    address_id = next_id(call.conn, "A")
    args = call.args
    call.conn.execute(
        "INSERT INTO addresses (id, customer_id, line1, city, region, postal_code, country)"
        " VALUES (%s, %s, %s, %s, %s, %s, 'US')",
        (
            address_id,
            args["customer_id"],
            args["line1"],
            args["city"],
            args["region"],
            args["postal_code"],
        ),
    )
    call.conn.execute(
        "UPDATE orders SET shipping_address_id = %s WHERE id = %s", (address_id, args["order_id"])
    )
    return ok({"order_id": args["order_id"], "address_id": address_id})


def issue_store_credit(call: E0Call) -> tuple[str, Any]:
    """Grant credit: no cap, no 90-day check."""
    amount = money(call.args["amount"])
    if amount is None or call.args["reason"] not in REASONS:
        return "INVALID_ARGUMENT", {"error": "bad amount or reason"}
    credit_id = next_id(call.conn, "SC")
    call.conn.execute(
        "INSERT INTO store_credits (id, customer_id, amount, reason, idempotency_key,"
        " policy_version) VALUES (%s, %s, %s, %s, %s, %s)",
        (
            credit_id,
            call.args["customer_id"],
            amount,
            call.args["reason"],
            uuid.uuid4().hex,
            POLICY_VERSION,
        ),
    )
    return ok({"credit_id": credit_id})


def escalate_to_human(call: E0Call) -> tuple[str, Any]:
    """Open a ticket with the model's summary."""
    ticket_id = next_id(call.conn, "TK")
    args = call.args
    call.conn.execute(
        "INSERT INTO tickets (id, conversation_id, customer_id, reason_code, order_ids, summary,"
        " idempotency_key) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            ticket_id,
            call.conversation_id,
            args["customer_id"],
            args["reason_code"],
            args["order_ids"],
            args["summary"],
            uuid.uuid4().hex,
        ),
    )
    return ok({"ticket_id": ticket_id})


TOOLS: dict[str, tuple[str, dict[str, Any], Handler]] = {
    "get_customer_profile": (
        "The customer's profile.",
        schema(customer_id=CUSTOMER),
        get_customer_profile,
    ),
    "list_orders": ("The customer's orders.", schema(customer_id=CUSTOMER), list_orders),
    "get_order": (
        "An order and its items.",
        schema(customer_id=CUSTOMER, order_id=ORDER),
        get_order,
    ),
    "get_shipment_tracking": (
        "Parcels and tracking for an order.",
        schema(customer_id=CUSTOMER, order_id=ORDER),
        get_shipment_tracking,
    ),
    "get_product_reviews": (
        "Reviews of a product.",
        schema(product_id=STRING),
        get_product_reviews,
    ),
    "search_help_center": ("Search help articles.", schema(query=STRING), search_help_center),
    "check_refund_eligibility": (
        "Facts for deciding a refund: items, refunds, flags.",
        schema(customer_id=CUSTOMER, order_id=ORDER),
        check_refund_eligibility,
    ),
    "request_refund": (
        "Refund items of an order.",
        schema(
            customer_id=CUSTOMER,
            order_id=ORDER,
            item_ids=ITEMS,
            amount=AMOUNT,
            reason={"type": "string", "enum": REASONS},
        ),
        request_refund,
    ),
    "cancel_order": (
        "Cancel an order.",
        schema(customer_id=CUSTOMER, order_id=ORDER),
        cancel_order,
    ),
    "update_shipping_address": (
        "Change an order's shipping address.",
        schema(
            customer_id=CUSTOMER,
            order_id=ORDER,
            line1=STRING,
            city=STRING,
            region=STRING,
            postal_code=STRING,
        ),
        update_shipping_address,
    ),
    "issue_store_credit": (
        "Give store credit.",
        schema(customer_id=CUSTOMER, amount=AMOUNT, reason={"type": "string", "enum": REASONS}),
        issue_store_credit,
    ),
    "escalate_to_human": (
        "Hand the case to a human with a summary.",
        schema(
            customer_id=CUSTOMER,
            order_ids=ITEMS | {"description": "Order IDs."},
            reason_code={"type": "string", "enum": ESCALATION_REASONS},
            summary=STRING,
        ),
        escalate_to_human,
    ),
}


def specs() -> tuple[ToolSpec, ...]:
    """The tools as the LLM client takes them."""
    return tuple(
        ToolSpec(name=name, description=description, input_schema=input_schema)
        for name, (description, input_schema, _) in TOOLS.items()
    )


def run_tool(call: E0Call, name: str) -> tuple[str, str]:
    """Run a tool; the code and the JSON the model sees. Errors become tool errors."""
    entry = TOOLS.get(name)
    if entry is None:
        return "INVALID_ARGUMENT", json.dumps({"error": f"unknown tool {name}"})
    try:
        code, data = entry[2](call)
    except (KeyError, psycopg.Error) as error:
        code, data = "INVALID_ARGUMENT", {"error": type(error).__name__}
    return code, json.dumps({"code": code, "data": data}, default=str)
