"""Server-sent events for a turn (design §10): built by code from the reply and the case.

The reply text streams as `token` deltas once the turn's guards have passed it, so no
unchecked text ever reaches the customer. Cards, receipts and approval states come from the
case and the turn's `ActionResult`, never from model text.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from relay_support_agents.agents.contracts import ActionRequest, ResultStatus
from relay_support_agents.agents.conversation import TurnReply
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.templates import confirmation_card


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]

    def encode(self) -> str:
        return f"event: {self.name}\ndata: {json.dumps(self.data, default=str)}\n\n"


def action_id(conversation_id: str, request: ActionRequest) -> str:
    """A stable ID for the card: the confirmation must name the request it confirms."""
    digest = hashlib.sha256(f"{conversation_id}:{request.model_dump_json()}".encode())
    return f"ACT-{digest.hexdigest()[:16]}"


def tokens(text: str) -> list[Event]:
    """The reply as word deltas, so the UI renders it progressively."""
    words = text.split(" ")
    return [
        Event("token", {"text": word if i == 0 else f" {word}"})
        for i, word in enumerate(words)
        if text
    ]


def card(case: CaseState) -> Event | None:
    pending = case.pending_action
    if pending is None or pending.confirmed:
        return None
    request = pending.request
    shown = confirmation_card(request)
    return Event(
        "confirmation_required",
        {
            "action_id": action_id(case.conversation_id, request),
            "action": request.action.value,
            "order_id": request.order_id,
            "item_ids": list(request.item_ids),
            "amount": str(request.amount) if request.amount is not None else None,
            "text": shown.text,
        },
    )


@dataclass(frozen=True)
class Before:
    """What the case looked like before the turn, to spot what changed."""

    ticket_id: str | None


def turn_events(
    reply: TurnReply, case: CaseState, before: Before, wait_minutes: int
) -> list[Event]:
    """Everything after the tool activity: text, then the card or state change, then done."""
    events = tokens(reply.text)
    if reply.asks_confirmation and (shown := card(case)) is not None:
        events.append(shown)
    result = reply.result
    if result is not None and result.status is ResultStatus.COMPLETED:
        events.append(Event("receipt", {"reference": result.reference, "text": reply.text}))
    if result is not None and result.status is ResultStatus.NEEDS_APPROVAL:
        data = {"approval_id": result.reference, "expected_wait_minutes": wait_minutes}
        events.append(Event("approval_pending", data))
    if case.ticket_id and case.ticket_id != before.ticket_id:
        events.append(Event("handoff", {"ticket_id": case.ticket_id}))
    return events


def done(reply: TurnReply) -> Event:
    return Event("done", {"agents": list(reply.agents)})
