"""The handoff guard: the only path from Support to a write tool (design §7.3, §8.4).

Support → `check_action_request` → confirmation card (code) → customer "yes" (code) → Actions.
Security-sensitive: see .github/CODEOWNERS. Any change to `ActionRequest` must update this
guard and its tests.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import psycopg
from pydantic import BaseModel, ValidationError

from relay_support_agents.agents.contracts import ActionKind, ActionRequest
from relay_support_agents.agents.state import CaseState, PendingAction
from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args


class HandoffRejection(StrEnum):
    """Why the guard refused a request; Support sees only this code."""

    INVALID_SCHEMA = "invalid_schema"
    ORDER_NOT_VERIFIED = "order_not_verified"
    ITEM_NOT_IN_ORDER = "item_not_in_order"
    MISSING_FIELD = "missing_field"
    UNEXPECTED_FIELD = "unexpected_field"
    NO_ELIGIBILITY_CHECK = "no_eligibility_check"
    ABOVE_ELIGIBLE_AMOUNT = "above_eligible_amount"
    UNKNOWN_ADDRESS_DRAFT = "unknown_address_draft"
    PENDING_ACTION_EXISTS = "pending_action_exists"
    NOT_ALLOWED_NOW = "not_allowed_now"


@dataclass(frozen=True)
class FieldRule:
    """Which optional fields an action needs (`required`) and must leave empty (the rest)."""

    required: frozenset[str]


OPTIONAL_FIELDS = frozenset({"item_ids", "amount", "address_draft_id"})
FIELD_RULES: Mapping[ActionKind, FieldRule] = {
    ActionKind.REFUND: FieldRule(frozenset({"item_ids", "amount"})),
    ActionKind.CANCEL_ORDER: FieldRule(frozenset()),
    ActionKind.UPDATE_ADDRESS: FieldRule(frozenset({"address_draft_id"})),
    ActionKind.STORE_CREDIT: FieldRule(frozenset({"amount"})),
}


@dataclass(frozen=True)
class HandoffCheck:
    """The guard's answer: a validated request, or a rejection code."""

    request: ActionRequest | None
    rejection: HandoffRejection | None

    @property
    def accepted(self) -> bool:
        return self.rejection is None


def reject(code: HandoffRejection) -> HandoffCheck:
    return HandoffCheck(None, code)


def parse_request(raw: str | Mapping[str, Any]) -> ActionRequest | None:
    """Validate strictly from JSON, so nothing is coerced; `None` if anything is off."""
    text = raw if isinstance(raw, str) else json.dumps(dict(raw), default=str)
    try:
        return ActionRequest.model_validate_json(text)
    except ValidationError:
        return None


def field_problem(request: ActionRequest) -> HandoffRejection | None:
    """The fields this action needs are set, and the others are empty."""
    filled = {name for name in OPTIONAL_FIELDS if getattr(request, name) not in (None, ())}
    required = FIELD_RULES[request.action].required
    if required - filled:
        return HandoffRejection.MISSING_FIELD
    if filled - required:
        return HandoffRejection.UNEXPECTED_FIELD
    return None


def state_problem(request: ActionRequest, state: CaseState) -> HandoffRejection | None:
    """One action at a time, and none while escalated or waiting for an approval."""
    if state.escalated or state.pending_approval is not None:
        return HandoffRejection.NOT_ALLOWED_NOW
    if state.pending_action is not None:
        return HandoffRejection.PENDING_ACTION_EXISTS
    return None


def fact_problem(request: ActionRequest, state: CaseState) -> HandoffRejection | None:
    """Every ID came from a tool for this customer; the amount is within the last check."""
    order = state.verified_orders.get(request.order_id)
    if order is None:
        return HandoffRejection.ORDER_NOT_VERIFIED
    if not set(request.item_ids) <= order.item_ids:
        return HandoffRejection.ITEM_NOT_IN_ORDER
    if request.address_draft_id and request.address_draft_id not in state.address_drafts:
        return HandoffRejection.UNKNOWN_ADDRESS_DRAFT
    if request.action is ActionKind.REFUND:
        return eligibility_problem(request, state)
    return None


def eligibility_problem(request: ActionRequest, state: CaseState) -> HandoffRejection | None:
    """A refund needs an eligibility check for exactly these items, and stays within it."""
    fact = state.eligibility
    if fact is None or fact.order_id != request.order_id:
        return HandoffRejection.NO_ELIGIBILITY_CHECK
    if fact.item_ids != frozenset(request.item_ids):
        return HandoffRejection.NO_ELIGIBILITY_CHECK
    if request.amount is None or request.amount > fact.refundable:
        return HandoffRejection.ABOVE_ELIGIBLE_AMOUNT
    return None


def check_action_request(raw: str | Mapping[str, Any], state: CaseState) -> HandoffCheck:
    """Run every check, in order; the first failure is the rejection."""
    request = parse_request(raw)
    if request is None:
        return reject(HandoffRejection.INVALID_SCHEMA)
    for problem in (field_problem(request), state_problem(request, state)):
        if problem is not None:
            return reject(problem)
    problem = fact_problem(request, state)
    return reject(problem) if problem else HandoffCheck(request, None)


def hold_for_confirmation(state: CaseState, request: ActionRequest) -> CaseState:
    """Keep an accepted request until the customer answers the confirmation card."""
    return state.model_copy(update={"pending_action": PendingAction(request=request)})


@dataclass(frozen=True)
class HandoffRecord:
    """One handoff for the `handoffs` table. `payload` is a validated contract or empty."""

    conversation_id: str
    turn: int
    from_agent: str
    to_agent: str
    contract: str
    payload: Mapping[str, Any]
    rejection: str | None = None


def contract_payload(model: BaseModel | None) -> dict[str, Any]:
    """A validated contract as JSON data; nothing for a rejected one (it may hold free text)."""
    return model.model_dump(mode="json") if model is not None else {}


INSERT_HANDOFF = """
INSERT INTO handoffs
  (conversation_id, turn, from_agent, to_agent, contract, payload, result, reject_reason)
VALUES (%(conversation_id)s, %(turn)s, %(from_agent)s, %(to_agent)s, %(contract)s,
        %(payload)s, %(result)s, %(reject_reason)s)
"""


def record_handoff(conn: psycopg.Connection, record: HandoffRecord, *, now: datetime) -> None:
    """Write the handoff and its audit entry in one transaction, accepted or rejected."""
    result = "rejected" if record.rejection else "accepted"
    with conn.transaction():
        conn.execute(
            INSERT_HANDOFF,
            {
                "conversation_id": record.conversation_id,
                "turn": record.turn,
                "from_agent": record.from_agent,
                "to_agent": record.to_agent,
                "contract": record.contract,
                "payload": json.dumps(dict(record.payload), sort_keys=True),
                "result": result,
                "reject_reason": record.rejection,
            },
        )
        append(conn, audit_entry(record, result, now))


def audit_entry(record: HandoffRecord, result: str, now: datetime) -> AuditEntry:
    return AuditEntry(
        ts=now,
        actor_type=ActorType.AGENT if record.from_agent != "code" else ActorType.SYSTEM,
        actor_id=record.from_agent,
        action=f"handoff.{record.contract}",
        args_hash=hash_args(record.payload),
        result_code=record.rejection or result,
        conversation_id=record.conversation_id,
    )


def confirmed_request(state: CaseState) -> ActionRequest | None:
    """The request Actions may work on: accepted by the guard and confirmed by the customer."""
    pending = state.pending_action
    return pending.request if pending is not None and pending.confirmed else None
