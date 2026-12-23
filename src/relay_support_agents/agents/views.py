"""Per-agent context views, rendered by code from `CaseState` (design §8.10).

The case summary holds only facts code verified (IDs, statuses, amounts, events), never
model text. The customer's own words reach a model only as quoted data.
"""

from relay_support_agents.agents.state import CaseState, Line, Speaker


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


HISTORY_LINES = 6


def history(case: CaseState) -> str:
    """Earlier lines of the conversation; the latest customer message is shown on its own."""
    earlier = case.transcript[:-1] if case.transcript else ()
    return transcript_text(earlier, HISTORY_LINES) or "(none)"


def support_view(case: CaseState, message: str, notices: tuple[str, ...]) -> str:
    """Facts, recent conversation, code notices (rejections) and the latest message."""
    parts = [
        f"Open state: {open_state(case)}",
        f"Case summary:\n{case_summary(case)}",
        f"Earlier conversation:\n{history(case)}",
    ]
    if notices:
        parts.append("Notices from the system:\n" + "\n".join(f"- {n}" for n in notices))
    parts.append(f"Latest customer message:\n{quote(message)}")
    return "\n\n".join(parts)


def escalation_view(case: CaseState, message: str, reason: str) -> str:
    """What the Escalation agent needs for a factual summary: facts, why, and the words."""
    return "\n\n".join(
        [
            f"Escalation reason: {reason}",
            f"Case summary:\n{case_summary(case)}",
            f"Earlier conversation:\n{history(case)}",
            f"Latest customer message:\n{quote(message)}",
        ]
    )
