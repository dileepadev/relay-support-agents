"""`CaseState`: what code knows about one conversation, written only by code.

Agents never write it; they read a view of it (design §8.4, §8.10). The orchestrator (#21)
adds the budget counters and the checkpointer around it.
"""

from decimal import Decimal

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


class CaseState(BaseModel):
    """The case's facts. Change it with `model_copy(update=...)`, never in place."""

    model_config = FROZEN

    conversation_id: str
    customer_id: str
    verified_orders: dict[str, VerifiedOrder] = {}
    eligibility: EligibilityFact | None = None
    pending_action: PendingAction | None = None
    address_drafts: frozenset[str] = frozenset()
    pending_approval: str | None = None
    escalated: bool = False
    risk_flags: frozenset[RiskFlag] = frozenset()
    handoff_count: int = 0
    turn: int = 0
