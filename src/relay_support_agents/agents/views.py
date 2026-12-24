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
