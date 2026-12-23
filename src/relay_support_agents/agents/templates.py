"""Customer-facing text that code writes, never an agent (design §7.3, ADR 013).

The confirmation card is filled only with IDs, enum values and amounts from a validated
`ActionRequest`. The customer's reply to it is read here, by code: a typed "yes" never goes
to a model.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from relay_support_agents.agents.contracts import (
    ActionKind,
    ActionRequest,
    ActionResult,
    ResultStatus,
)
from relay_support_agents.agents.state import CaseState
from relay_support_agents.domain.policy import REASON_TEXT, ReasonCode


class Reply(StrEnum):
    """The customer's answer to a confirmation card."""

    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"


YES_WORDS = frozenset({"yes", "y", "yes please", "confirm", "confirmed", "go ahead", "do it"})
NO_WORDS = frozenset({"no", "n", "no thanks", "cancel", "stop", "don't", "do not"})

CARD_TEXT: dict[ActionKind, str] = {
    ActionKind.REFUND: "Refund USD {amount} for {items} on order {order_id} (reason: {reason}).",
    ActionKind.CANCEL_ORDER: "Cancel order {order_id} (reason: {reason}).",
    ActionKind.UPDATE_ADDRESS: (
        "Change the shipping address of order {order_id} to the address you entered "
        "({address_draft_id}). You'll get a one-time code to confirm it."
    ),
    ActionKind.STORE_CREDIT: (
        "Add USD {amount} store credit for order {order_id} (reason: {reason})."
    ),
}
CARD_QUESTION = "Reply yes to confirm or no to cancel."


@dataclass(frozen=True)
class ConfirmationCard:
    """What the chat shows; `text` is built from the request fields only."""

    action: ActionKind
    order_id: str
    text: str


def confirmation_card(request: ActionRequest) -> ConfirmationCard:
    """Render the card for an accepted request."""
    text = CARD_TEXT[request.action].format(
        amount=request.amount,
        items=", ".join(request.item_ids),
        order_id=request.order_id,
        reason=request.reason.value.replace("_", " "),
        address_draft_id=request.address_draft_id,
    )
    return ConfirmationCard(request.action, request.order_id, f"{text} {CARD_QUESTION}")


def read_reply(text: str) -> Reply:
    """Exact yes or no words only; anything else is unclear and nothing happens."""
    words = " ".join(re.sub(r"[^a-z' ]", " ", text.lower()).split())
    if words in YES_WORDS:
        return Reply.YES
    if words in NO_WORDS:
        return Reply.NO
    return Reply.UNCLEAR


def apply_reply(state: CaseState, reply: Reply) -> CaseState:
    """Yes confirms the pending action; no drops it; unclear changes nothing."""
    pending = state.pending_action
    if pending is None or reply is Reply.UNCLEAR:
        return state
    if reply is Reply.NO:
        return state.model_copy(update={"pending_action": None})
    return state.model_copy(
        update={"pending_action": pending.model_copy(update={"confirmed": True})}
    )


RECEIPT_TEXT: dict[ResultStatus, str] = {
    ResultStatus.COMPLETED: "Done. Your request went through (reference {reference}).",
    ResultStatus.NEEDS_APPROVAL: (
        "A specialist needs to approve this, usually within 30 minutes. "
        "I'll update you here as soon as they decide (reference {reference})."
    ),
    ResultStatus.DENIED: "I couldn't do that. {reason}",
    ResultStatus.NEEDS_SECURE_INPUT: (
        "To confirm the new address, please enter the one-time code we sent you in the "
        "secure box below. Don't type it in the chat."
    ),
    ResultStatus.ESCALATE: "A person on our team needs to look at this.",
    ResultStatus.FAILED: "Something went wrong on our side, and nothing was changed.",
}
GENERIC_DENIAL = "Our policy doesn't allow it in this case."
DONE_TEXT = "Done. Your request went through."
APPROVAL_REJECTED_TEXT = (
    "A specialist reviewed your request and couldn't approve it, so nothing was changed. "
    "Is there anything else I can help with?"
)
APPROVAL_EXPIRED_TEXT = (
    "Your request wasn't decided in time, so it expired and nothing was changed. "
    "You can ask again if you still need it."
)
APPROVAL_LEAD_TEXT = (
    "This is taking longer than usual, so I've asked a team lead to look at it (ticket {ticket}). "
    "Nothing has changed yet; I'll update you here."
)
ACTION_UNAVAILABLE_TEXT = (
    "I couldn't complete that just now, and nothing has changed yet. Your request is saved, "
    "and a person on our team will finish it (ticket {ticket})."
)


def receipt(result: ActionResult) -> str:
    """The customer's receipt, from the result's fields; the reason text comes from code."""
    if result.status is ResultStatus.COMPLETED and result.reference is None:
        return DONE_TEXT
    reason = denial_reason(result.reason_code)
    reference = result.reference or "pending"
    return RECEIPT_TEXT[result.status].format(reference=reference, reason=reason)


def denial_reason(code: ReasonCode | None) -> str:
    """The policy engine's customer-safe text, when it needs no numbers filled in."""
    if code is None:
        return GENERIC_DENIAL
    text = REASON_TEXT[code]
    return GENERIC_DENIAL if "{" in text else text
