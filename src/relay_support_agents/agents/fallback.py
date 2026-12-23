"""Escalation in code: when the agents can't (budgets, failures), a ticket and a fixed message.

Never loops back to an agent (design §8.4). The ticket's summary is the code-built case
summary; the idempotency key is derived from the conversation and turn, so a retry
doesn't open a second ticket.
"""

import hashlib

from relay_support_agents.agents.ports import ToolPort
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.views import case_summary
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.mcp_server.services.tickets import EscalationReason

HANDOFF_MESSAGE = (
    "I've passed your case to a person on our team (ticket {ticket}). "
    "They'll follow up with you here."
)
NO_TICKET_MESSAGE = (
    "I'm sorry, I can't finish this here. A person on our team will follow up with you."
)
MAX_SUMMARY = 2000


def code_key(case: CaseState, purpose: str) -> str:
    raw = f"{case.conversation_id}:{case.turn}:{purpose}".encode()
    return hashlib.sha256(raw).hexdigest()[:40]


async def escalate_in_code(
    port: ToolPort,
    case: CaseState,
    reason: EscalationReason,
    agent: AgentName = AgentName.ESCALATION,
) -> tuple[str, CaseState]:
    """Open a ticket as `agent` (Escalation, or the single baseline); message and case."""
    if case.ticket_id:
        return HANDOFF_MESSAGE.format(ticket=case.ticket_id), case
    arguments = {
        "reason_code": reason.value,
        "order_ids": sorted(case.verified_orders)[:5],
        "summary": ("[Code-generated summary]\n" + case_summary(case))[:MAX_SUMMARY],
        "idempotency_key": code_key(case, "code-escalation"),
    }
    reply = await port.call(agent, "escalate_to_human", arguments)
    if reply.code != "OK":
        return NO_TICKET_MESSAGE, case.model_copy(update={"escalated": True})
    ticket = str(reply.data["ticket_id"])
    case = case.model_copy(update={"escalated": True, "ticket_id": ticket})
    return HANDOFF_MESSAGE.format(ticket=ticket), case.with_event(f"Ticket {ticket} opened.")
