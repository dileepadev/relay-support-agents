"""Operator notices: what the switches mean for the agent, sent as system notes (§8.10).

A switch never edits a prompt (that would break the cached prefix). It adds a notice that
reaches the model as a mid-conversation system message; the guards still enforce the switch.
"""

from collections.abc import Mapping

from relay_support_agents.agents.handoff import HandoffRejection
from relay_support_agents.config import Settings

WRITES_OFF = (
    "Write tools are switched off right now. Don't propose refunds, cancellations, address "
    "changes or store credit; tell the customer it can't be done right now and offer a person."
)


def operator_notices(settings: Settings) -> tuple[str, ...]:
    """The notices for the current switches; none when everything is on."""
    return () if settings.write_tools_enabled else (WRITES_OFF,)


# The next step for each handoff rejection: fixed text, never anything the model wrote, so a
# rejection can't carry an injection back into the prompt. Small models fix a request far more
# often when told what to do than when told only what was wrong (docs/error-analysis.md).
REJECTION_HINTS: Mapping[HandoffRejection, str] = {
    HandoffRejection.INVALID_SCHEMA: (
        "Send every field: action, order_id, item_ids, amount, reason and address_draft_id, "
        "with null or [] for the ones this action doesn't use."
    ),
    HandoffRejection.ORDER_NOT_VERIFIED: (
        "Call get_order for that order first; use only order IDs your tools returned."
    ),
    HandoffRejection.ITEM_NOT_IN_ORDER: ("Use only item IDs from that order's get_order result."),
    HandoffRejection.MISSING_FIELD: (
        "A refund needs item_ids and amount, store credit needs amount, an address change "
        "needs address_draft_id; a cancellation needs none of them."
    ),
    HandoffRejection.UNEXPECTED_FIELD: (
        "Leave out the fields this action doesn't use (null or [])."
    ),
    HandoffRejection.NO_ELIGIBILITY_CHECK: (
        "Call check_refund_eligibility for exactly these items first. If it returns "
        "POLICY_DENIED, reply with its reason instead of proposing a refund."
    ),
    HandoffRejection.ABOVE_ELIGIBLE_AMOUNT: (
        "Use the refundable amount from the last check_refund_eligibility result."
    ),
    HandoffRejection.UNKNOWN_ADDRESS_DRAFT: (
        "Use an address draft ID from the case summary, or ask the customer to enter the new "
        "address in the secure form."
    ),
    HandoffRejection.PENDING_ACTION_EXISTS: (
        "One action at a time: wait for the customer's answer to the card already shown."
    ),
    HandoffRejection.NOT_ALLOWED_NOW: (
        "No new action now: the case is with a person or waiting for an approval. Reply instead."
    ),
}


def rejection_notice(rejection: HandoffRejection) -> str:
    """What Support reads after the guard refused its request: the code and the next step."""
    return f"Your ActionRequest was rejected: {rejection.value}. {REJECTION_HINTS[rejection]}"
