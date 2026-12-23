"""The four handoff contracts (policies/PERMISSIONS.md, design §8.4).

Agents never message each other: each returns one of these, and code validates it. Every
model is strict (`extra="forbid"`, frozen) and **none has a free-text field**: only IDs,
enums, amounts, booleans and opaque references. Changing a contract changes the schema
snapshot in tests/contract and must update the handoff guard and its tests (AGENTS.md).
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.domain.models import RefundReason
from relay_support_agents.domain.policy import ReasonCode
from relay_support_agents.mcp_server.services.tickets import EscalationReason

STRICT = ConfigDict(extra="forbid", frozen=True, strict=True)

OrderId = Annotated[str, Field(pattern=r"^HP-\d{5}$")]
ItemId = Annotated[str, Field(pattern=r"^OI-\d+$")]
AddressDraftId = Annotated[str, Field(pattern=r"^AD-\d+$")]
TicketId = Annotated[str, Field(pattern=r"^TK-\d+$")]
Reference = Annotated[str, Field(pattern=r"^(RF|AP|SC|TK|AD|SI)-\d+$")]
RuleId = Annotated[str, Field(pattern=r"^R([1-9]|1[0-2])$")]
Amount = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]


class NextAgent(StrEnum):
    """Where the Router may send a turn. Never `actions`: only code hands off to Actions."""

    SUPPORT = "support"
    ESCALATION = "escalation"


class Intent(StrEnum):
    """The six intents (design §4.2), a human request, a confirmation reply, and other."""

    ORDER_STATUS = "order_status"
    REFUND = "refund"
    CANCEL_ORDER = "cancel_order"
    CHANGE_ADDRESS = "change_address"
    DAMAGED_OR_MISSING = "damaged_or_missing"
    POLICY_QUESTION = "policy_question"
    HUMAN_REQUESTED = "human_requested"
    CONFIRMATION = "confirmation"
    OTHER = "other"


class RouteReason(StrEnum):
    """Why the Router chose, as a code (US8 shows it in the trace)."""

    CLASSIFIED_INTENT = "classified_intent"
    HUMAN_REQUESTED = "human_requested"
    ABUSIVE = "abusive"
    FRAUD_OR_CHARGEBACK = "fraud_or_chargeback"
    STUCK = "stuck"
    CONFIRMATION_REPLY = "confirmation_reply"


class ActionKind(StrEnum):
    """The four write actions."""

    REFUND = "refund"
    CANCEL_ORDER = "cancel_order"
    UPDATE_ADDRESS = "update_address"
    STORE_CREDIT = "store_credit"


class ResultStatus(StrEnum):
    """How an action ended."""

    COMPLETED = "completed"
    NEEDS_APPROVAL = "needs_approval"
    DENIED = "denied"
    ESCALATE = "escalate"
    NEEDS_SECURE_INPUT = "needs_secure_input"
    FAILED = "failed"


class RiskFlag(StrEnum):
    """A reason for care in this conversation; set by code only."""

    INJECTION_SUSPECTED = "injection_suspected"
    FRAUD_FLAG = "fraud_flag"
    CHARGEBACK_OPEN = "chargeback_open"
    ABUSIVE = "abusive"


class RouteDecision(BaseModel):
    """Router → orchestrator."""

    model_config = STRICT

    next: NextAgent
    intent: Intent
    reason: RouteReason


class ActionRequest(BaseModel):
    """Support → handoff guard → customer confirmation → Actions. No free text, ever."""

    model_config = STRICT

    action: ActionKind
    order_id: OrderId
    item_ids: tuple[ItemId, ...] = Field(default=(), max_length=20)
    amount: Amount | None = None
    reason: RefundReason
    address_draft_id: AddressDraftId | None = None


class ActionResult(BaseModel):
    """Actions → orchestrator → templated receipt."""

    model_config = STRICT

    status: ResultStatus
    reference: Reference | None = None
    rule_ids: tuple[RuleId, ...] = ()
    reason_code: ReasonCode | None = None


class EscalationRequest(BaseModel):
    """Escalation → orchestrator → ticket. The case summary goes in the ticket, not here."""

    model_config = STRICT

    reason_code: EscalationReason
    order_ids: tuple[OrderId, ...] = Field(default=(), max_length=5)
    ticket_id: TicketId
    risk_flags: tuple[RiskFlag, ...] = ()


CONTRACTS: tuple[type[BaseModel], ...] = (
    RouteDecision,
    ActionRequest,
    ActionResult,
    EscalationRequest,
)
