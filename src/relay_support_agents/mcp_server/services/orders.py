"""`cancel_order` (R7) and `update_shipping_address` (R8), in the caller's transaction."""

from psycopg.rows import dict_row

from relay_support_agents.domain.models import Customer
from relay_support_agents.domain.policy import (
    Route,
    decide_address_change,
    decide_cancellation,
)
from relay_support_agents.domain.secure_input import AddressCheck, consume
from relay_support_agents.mcp_server.services.common import (
    NEEDS_SECURE_INPUT,
    OK,
    WriteContext,
    next_id,
    not_found,
    refused,
)
from relay_support_agents.mcp_server.store import fetch_customer, fetch_order, to_order
from relay_support_agents.mcp_server.tool_audit import ToolOutcome

CANCEL = "UPDATE orders SET status = 'cancelled' WHERE id = %s AND status = ANY(%s)"
DRAFT = """
SELECT id, line1, line2, city, region, postal_code, country FROM address_drafts
WHERE id = %s AND customer_id = %s AND status = 'pending'
FOR UPDATE
"""
NEW_ADDRESS = """
INSERT INTO addresses (id, customer_id, line1, line2, city, region, postal_code, country)
VALUES (%(id)s, %(customer_id)s, %(line1)s, %(line2)s, %(city)s, %(region)s, %(postal_code)s,
        %(country)s)
"""
SET_SHIPPING = "UPDATE orders SET shipping_address_id = %s WHERE id = %s"
DRAFT_APPLIED = "UPDATE address_drafts SET status = 'applied' WHERE id = %s"


def _customer(ctx: WriteContext) -> Customer | None:
    row = fetch_customer(ctx.conn, ctx.identity.customer_id)
    return None if row is None else Customer(id=row["id"], fraud_flag=row["fraud_flag"])


def cancel_order(ctx: WriteContext, order_id: str) -> ToolOutcome:
    """Cancel the customer's order if R6 and R7 allow it."""
    customer = _customer(ctx)
    row = fetch_order(ctx.conn, ctx.identity.customer_id, order_id)
    if customer is None or row is None:
        return not_found(f"order {order_id}")
    decision = decide_cancellation(customer, to_order(row), ctx.policy)
    if decision.route is not Route.AUTO:
        return refused(decision, f"Cancel {order_id}")
    allowed = [status.value for status in ctx.policy.cancellation.allowed_order_statuses]
    if ctx.conn.execute(CANCEL, (order_id, allowed)).rowcount != 1:
        raise RuntimeError(f"order {order_id} changed status during the cancellation")
    data = {
        "order_id": order_id,
        "status": "cancelled",
        "rule_ids": list(decision.rule_ids),
        "policy_version": decision.policy_version,
    }
    return ToolOutcome(
        code=OK,
        data=data,
        policy_version=decision.policy_version,
        summary=f"Order {order_id} cancelled.",
    )


def update_shipping_address(ctx: WriteContext, order_id: str, draft_id: str) -> ToolOutcome:
    """Apply a validated address draft once R6, R8 and a verified one-time code allow it."""
    customer = _customer(ctx)
    row = fetch_order(ctx.conn, ctx.identity.customer_id, order_id)
    with ctx.conn.cursor(row_factory=dict_row) as cursor:
        draft = cursor.execute(DRAFT, (draft_id, ctx.identity.customer_id)).fetchone()
    if customer is None or row is None or draft is None:
        return not_found(f"order {order_id} with address draft {draft_id}")
    order = to_order(row)
    decision = decide_address_change(customer, order, code_verified=True, policy=ctx.policy)
    if decision.route is not Route.AUTO:
        return refused(decision, f"Address change on {order_id}")
    check = AddressCheck(ctx.identity.customer_id, order_id, draft_id)
    if ctx.policy.address_change.requires_one_time_code and not consume(ctx.conn, check, ctx.now):
        return ToolOutcome(
            code=NEEDS_SECURE_INPUT,
            data={"order_id": order_id, "address_draft_id": draft_id, "rule_ids": ["R8"]},
            policy_version=decision.policy_version,
            summary="The customer must enter a one-time code in the secure field first.",
        )
    address_id = next_id(ctx.conn, "A")
    ctx.conn.execute(
        NEW_ADDRESS, {**draft, "id": address_id, "customer_id": ctx.identity.customer_id}
    )
    ctx.conn.execute(SET_SHIPPING, (address_id, order_id))
    ctx.conn.execute(DRAFT_APPLIED, (draft_id,))
    data = {
        "order_id": order_id,
        "address_draft_id": draft_id,
        "status": "applied",
        "rule_ids": list(decision.rule_ids),
        "policy_version": decision.policy_version,
    }
    return ToolOutcome(
        code=OK,
        data=data,
        policy_version=decision.policy_version,
        summary=f"Shipping address of {order_id} updated.",
    )
