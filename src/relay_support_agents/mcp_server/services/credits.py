"""`issue_store_credit` (R10), in the caller's transaction."""

from dataclasses import dataclass
from decimal import Decimal

from relay_support_agents.domain.models import Customer, RefundReason
from relay_support_agents.domain.policy import CreditRequest, Route, decide_goodwill_credit
from relay_support_agents.mcp_server.services.common import (
    OK,
    WriteContext,
    conversation_risk_flagged,
    lock,
    next_id,
    not_found,
    refused,
)
from relay_support_agents.mcp_server.store import fetch_customer, fetch_order, money, to_order
from relay_support_agents.mcp_server.tool_audit import ToolOutcome

LAST_GRANT = "SELECT max(created_at) FROM store_credits WHERE customer_id = %s"
INSERT_CREDIT = """
INSERT INTO store_credits (id, customer_id, order_id, amount, reason, idempotency_key,
                           policy_version, created_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""


@dataclass(frozen=True)
class CreditCall:
    """The validated arguments of one `issue_store_credit` call."""

    order_id: str
    amount: Decimal
    reason: RefundReason
    idempotency_key: str


def issue_store_credit(ctx: WriteContext, call: CreditCall) -> ToolOutcome:
    """Grant goodwill credit tied to one of the customer's orders if R6 and R10 allow it."""
    lock(ctx.conn, f"credits:{ctx.identity.customer_id}")
    customer = fetch_customer(ctx.conn, ctx.identity.customer_id)
    row = fetch_order(ctx.conn, ctx.identity.customer_id, call.order_id)
    if customer is None or row is None:
        return not_found(f"order {call.order_id}")
    last = ctx.conn.execute(LAST_GRANT, (ctx.identity.customer_id,)).fetchone()
    request = CreditRequest(
        customer=Customer(id=customer["id"], fraud_flag=customer["fraud_flag"]),
        amount=call.amount,
        last_grant_at=last[0] if last else None,
        order=to_order(row),
        risk_flagged=conversation_risk_flagged(ctx.conn, ctx.identity),
    )
    decision = decide_goodwill_credit(request, ctx.now, ctx.policy)
    if decision.route is not Route.AUTO:
        return refused(decision, f"Store credit on {call.order_id}")
    credit_id = next_id(ctx.conn, "SC")
    ctx.conn.execute(
        INSERT_CREDIT,
        (
            credit_id,
            ctx.identity.customer_id,
            call.order_id,
            call.amount,
            call.reason.value,
            call.idempotency_key,
            decision.policy_version,
            ctx.now,
        ),
    )
    data = {
        "store_credit_id": credit_id,
        "order_id": call.order_id,
        "amount": money(call.amount),
        "rule_ids": list(decision.rule_ids),
        "policy_version": decision.policy_version,
    }
    return ToolOutcome(
        code=OK,
        data=data,
        policy_version=decision.policy_version,
        summary=f"Store credit {credit_id} of {money(call.amount)} granted.",
    )
