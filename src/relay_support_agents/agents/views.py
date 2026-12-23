"""Per-agent context views, rendered by code from `CaseState` (design §8.10).

The case summary holds only facts code verified (IDs, statuses, amounts, events, the held
action, the ticket), never model text. The customer's own words reach a model only as
quoted data. Past `HistoryWindow`'s limits the view is compacted: older lines are left out
and the case summary carries the facts (the full transcript stays in `CaseState` for audit).
"""

from dataclasses import dataclass

from relay_support_agents.agents.state import CaseState, Line, Speaker

CHARS_PER_TOKEN = 4  # a free estimate; the model's tokenizer isn't called for a view


@dataclass(frozen=True)
class HistoryWindow:
    """When to compact: customer turns and estimated tokens (settings), and lines kept."""

    compact_turns: int
    compact_tokens: int
    keep_lines: int = 6


def quote(text: str) -> str:
    """The customer's words as data; tags inside are escaped like tool data."""
    safe = text.replace("<", "&lt;")
    return f"<customer_message>\n{safe}\n</customer_message>"


def case_summary(case: CaseState) -> str:
    """Facts only, one per line, in a fixed order."""
    lines = [f"Conversation {case.conversation_id}."]
    for order in sorted(case.verified_orders.values(), key=lambda o: o.order_id):
        items = ", ".join(sorted(order.item_ids)) or "items not looked up"
        lines.append(f"Order {order.order_id}: {order.status}; items {items}.")
    if case.eligibility is not None:
        fact = case.eligibility
        items = ", ".join(sorted(fact.item_ids))
        lines.append(
            f"Latest eligibility check: {fact.order_id} ({items}), refundable {fact.refundable}."
        )
    if held := held_action(case):
        lines.append(held)
    if case.ticket_id:
        lines.append(f"Ticket: {case.ticket_id}.")
    if case.address_drafts:
        lines.append(
            "New addresses entered in the secure form: "
            + ", ".join(sorted(case.address_drafts))
            + "."
        )
    lines.extend(case.events)
    if case.risk_flags:
        lines.append("Risk flags: " + ", ".join(sorted(case.risk_flags)) + ".")
    return "\n".join(lines)


def held_action(case: CaseState) -> str:
    """One line for an action waiting on confirmation or approval; empty when none."""
    pending = case.pending_action
    if pending is None:
        return ""
    request = pending.request
    items = ", ".join(request.item_ids) or "none"
    amount = f"USD {request.amount}" if request.amount is not None else "no amount"
    state = "confirmed by the customer" if pending.confirmed else "waiting for confirmation"
    return (
        f"Held action: {request.action.value} on {request.order_id}, items {items}, {amount}, "
        f"reason {request.reason.value} ({state})."
    )


def open_state(case: CaseState) -> str:
    if case.pending_approval:
        return f"Waiting for a specialist to decide approval {case.pending_approval}."
    if case.pending_action is not None:
        return "Waiting for the customer to confirm an action."
    if case.escalated:
        return f"Handed to a person (ticket {case.ticket_id or 'pending'})."
    return "Nothing pending."


def router_view(case: CaseState, message: str) -> str:
    """The latest message, the case summary and the open state; no tool data, no history."""
    return (
        f"Open state: {open_state(case)}\n\nCase summary:\n{case_summary(case)}\n\n"
        f"Latest customer message:\n{quote(message)}"
    )


def transcript_text(lines: tuple[Line, ...], last: int) -> str:
    shown = lines[-last:] if last else ()
    rendered = [
        quote(line.text) if line.speaker is Speaker.CUSTOMER else f"Assistant: {line.text}"
        for line in shown
    ]
    return "\n".join(rendered)


def estimate_tokens(lines: tuple[Line, ...]) -> int:
    return sum(len(line.text) for line in lines) // CHARS_PER_TOKEN


def needs_compaction(lines: tuple[Line, ...], window: HistoryWindow) -> bool:
    turns = sum(line.speaker is Speaker.CUSTOMER for line in lines)
    return turns > window.compact_turns or estimate_tokens(lines) > window.compact_tokens


def history(case: CaseState, window: HistoryWindow) -> str:
    """Earlier lines (the latest message is shown on its own), compacted past the window."""
    earlier = case.transcript[:-1] if case.transcript else ()
    if not needs_compaction(earlier, window):
        return transcript_text(earlier, len(earlier)) or "(none)"
    kept = earlier[-window.keep_lines :]
    left_out = len(earlier) - len(kept)
    note = f"({left_out} earlier messages left out; the case summary above has their facts.)"
    return f"{note}\n{transcript_text(kept, len(kept))}"


def support_view(case: CaseState, message: str, window: HistoryWindow) -> str:
    """Facts, the conversation so far and the latest message. Notices go as system notes."""
    return "\n\n".join(
        [
            f"Open state: {open_state(case)}",
            f"Case summary:\n{case_summary(case)}",
            f"Earlier conversation:\n{history(case, window)}",
            f"Latest customer message:\n{quote(message)}",
        ]
    )


def escalation_view(case: CaseState, message: str, reason: str, window: HistoryWindow) -> str:
    """What the Escalation agent needs for a factual summary: facts, why, and the words."""
    return "\n\n".join(
        [
            f"Escalation reason: {reason}",
            f"Case summary:\n{case_summary(case)}",
            f"Earlier conversation:\n{history(case, window)}",
            f"Latest customer message:\n{quote(message)}",
        ]
    )
