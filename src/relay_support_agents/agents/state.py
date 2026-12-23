"""`CaseState`: what code knows about one conversation, written only by code.

Agents never write it; they read a view of it (design §8.4, §8.10). The orchestrator (#21)
adds the budget counters and the checkpointer around it.
"""

from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from relay_support_agents.agents.contracts import ActionRequest, RiskFlag

FROZEN = ConfigDict(extra="forbid", frozen=True)


class VerifiedOrder(BaseModel):
    """An order a tool returned for this customer, with the item IDs it returned."""

    model_config = FROZEN

    order_id: str
    status: str
    item_ids: frozenset[str]


class EligibilityFact(BaseModel):
    """The latest `check_refund_eligibility` result, as code parsed it from the tool reply."""

    model_config = FROZEN

    order_id: str
    item_ids: frozenset[str]
    refundable: Decimal


class PendingAction(BaseModel):
    """An accepted `ActionRequest` waiting for, or holding, the customer's confirmation."""

    model_config = FROZEN

    request: ActionRequest
    confirmed: bool = False


class Speaker(StrEnum):
    """Who said a line of the conversation."""

    CUSTOMER = "customer"
    ASSISTANT = "assistant"


class Line(BaseModel):
    """One message as the customer saw it."""

    model_config = FROZEN

    speaker: Speaker
    text: str


class CaseState(BaseModel):
    """The case's facts. Change it with `model_copy(update=...)`, never in place.

    `events` are facts code wrote from IDs and enums ("refund RF-1 completed"), never model
    text. The counters feed the budgets (design §8.4).
    """

    model_config = FROZEN

    conversation_id: str
    customer_id: str
    agent_mode: str = "multi"
    verified_orders: dict[str, VerifiedOrder] = {}
    eligibility: EligibilityFact | None = None
    pending_action: PendingAction | None = None
    address_drafts: frozenset[str] = frozenset()
    pending_approval: str | None = None
    approval_lead_asked: bool = False
    escalated: bool = False
    ticket_id: str | None = None
    risk_flags: frozenset[RiskFlag] = frozenset()
    transcript: tuple[Line, ...] = ()
    events: tuple[str, ...] = ()
    turn: int = 0
    tool_calls_turn: int = 0
    tool_calls_total: int = 0
    seen_calls: frozenset[tuple[str, str]] = frozenset()
    rejections: int = 0
    cost_usd: Decimal = Decimal(0)

    def with_event(self, event: str) -> "CaseState":
        return self.model_copy(update={"events": (*self.events, event)})

    def verify_order(self, order_id: str, status: str, item_ids: frozenset[str]) -> "CaseState":
        """Record an order a tool returned; item IDs from earlier calls are kept."""
        known = self.verified_orders.get(order_id)
        items = item_ids | (known.item_ids if known else frozenset())
        order = VerifiedOrder(order_id=order_id, status=status, item_ids=items)
        orders = {**self.verified_orders, order_id: order}
        return self.model_copy(update={"verified_orders": orders})
