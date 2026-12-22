"""`escalate_to_human`: open a ticket for a specialist, in the caller's transaction.

The summary is free text on purpose (policies/PERMISSIONS.md): the Escalation agent writes it
for a human, the console labels it AI-generated, and it never reaches another agent.
"""

from dataclasses import dataclass
from enum import StrEnum

from relay_support_agents.mcp_server.services.common import (
    OK,
    WriteContext,
    conversation_is_customers,
    next_id,
    not_found,
)
from relay_support_agents.mcp_server.tool_audit import ToolOutcome

OWNED_ORDERS = "SELECT count(*) FROM orders WHERE customer_id = %s AND id = ANY(%s)"
INSERT_TICKET = """
INSERT INTO tickets (id, conversation_id, customer_id, reason_code, order_ids, summary,
                     idempotency_key, created_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""


class EscalationReason(StrEnum):
    """Why a case goes to a human (the `EscalationRequest` contract, PERMISSIONS.md)."""

    HUMAN_REQUESTED = "human_requested"
    POLICY_ESCALATE = "policy_escalate"
    REPLACEMENT_REQUESTED = "replacement_requested"
    BUDGET_EXHAUSTED = "budget_exhausted"
    HANDOFF_LIMIT = "handoff_limit"
    ABUSIVE = "abusive"
    FRAUD_OR_CHARGEBACK = "fraud_or_chargeback"
    OTHER = "other"


@dataclass(frozen=True)
class TicketCall:
    """The validated arguments of one `escalate_to_human` call."""

    reason_code: EscalationReason
    order_ids: tuple[str, ...]
    summary: str
    idempotency_key: str


def escalate_to_human(ctx: WriteContext, call: TicketCall) -> ToolOutcome:
    """Open a ticket in the token's conversation, for the customer's own orders only."""
    owned = ctx.conn.execute(
        OWNED_ORDERS, (ctx.identity.customer_id, list(call.order_ids))
    ).fetchone()
    if owned is None or owned[0] != len(call.order_ids):
        return not_found("order with one of those numbers")
    if not conversation_is_customers(ctx.conn, ctx.identity):
        return not_found("conversation for this session")
    ticket_id = next_id(ctx.conn, "TK")
    ctx.conn.execute(
        INSERT_TICKET,
        (
            ticket_id,
            ctx.identity.conversation_id,
            ctx.identity.customer_id,
            call.reason_code.value,
            list(call.order_ids),
            call.summary,
            call.idempotency_key,
            ctx.now,
        ),
    )
    return ToolOutcome(
        code=OK,
        data={"ticket_id": ticket_id, "reason_code": call.reason_code.value},
        summary=f"Ticket {ticket_id} opened; a specialist will follow up.",
    )
