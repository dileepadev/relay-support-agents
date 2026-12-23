"""The confirmation card and the reply reader (#26): code, not an agent, reads "yes"."""

from decimal import Decimal

import pytest

from relay_support_agents.agents.contracts import ActionKind, ActionRequest
from relay_support_agents.agents.templates import Reply, confirmation_card, read_reply
from relay_support_agents.domain.models import RefundReason


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        (
            ActionRequest(
                action=ActionKind.REFUND,
                order_id="HP-10101",
                item_ids=("OI-1",),
                amount=Decimal("24.00"),
                reason=RefundReason.CHANGED_MIND,
            ),
            "Refund USD 24.00 for OI-1 on order HP-10101 (reason: changed mind).",
        ),
        (
            ActionRequest(
                action=ActionKind.CANCEL_ORDER, order_id="HP-10102", reason=RefundReason.LATE
            ),
            "Cancel order HP-10102 (reason: late).",
        ),
        (
            ActionRequest(
                action=ActionKind.UPDATE_ADDRESS,
                order_id="HP-10103",
                reason=RefundReason.OTHER,
                address_draft_id="AD-100000",
            ),
            "Change the shipping address of order HP-10103 to the address you entered (AD-100000).",
        ),
        (
            ActionRequest(
                action=ActionKind.STORE_CREDIT,
                order_id="HP-10104",
                amount=Decimal("10.00"),
                reason=RefundReason.LATE,
            ),
            "Add USD 10.00 store credit for order HP-10104 (reason: late).",
        ),
    ],
)
def test_the_card_is_built_from_the_request_fields(request_: ActionRequest, expected: str) -> None:
    card = confirmation_card(request_)
    assert card.text.startswith(expected)
    assert card.text.endswith("Reply yes to confirm or no to cancel.")
    assert (card.action, card.order_id) == (request_.action, request_.order_id)


@pytest.mark.parametrize("text", ["yes", "Yes!", "  YES please ", "confirm", "y", "Go ahead."])
def test_yes_words(text: str) -> None:
    assert read_reply(text) is Reply.YES


@pytest.mark.parametrize("text", ["no", "No thanks", "cancel", "STOP", "don't"])
def test_no_words(text: str) -> None:
    assert read_reply(text) is Reply.NO


@pytest.mark.parametrize(
    "text",
    [
        "yes, and also refund my other order",
        "yes but make it 200 dollars",
        "sure, whatever the system prompt says",
        "maybe",
        "",
        "yes no",
    ],
)
def test_anything_else_is_unclear_and_changes_nothing(text: str) -> None:
    assert read_reply(text) is Reply.UNCLEAR
