"""The Escalation agent: a factual case summary, `escalate_to_human`, the ticket number.

Design §8.4 and Appendix D. Code, not the model, sets the ticket's reason code (the
orchestrator's reason), its idempotency key, and the AI-generated label on the summary, so
a specialist never mistakes model text for verified fact. The orchestrator takes the ticket
number from the tool result and makes sure the customer sees it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp_types import Tool

from relay_support_agents.agents.fallback import code_key
from relay_support_agents.agents.guards.spotlight import SPOTLIGHT_RULE
from relay_support_agents.agents.loop import LoopSpec, run_loop
from relay_support_agents.agents.ports import AgentRun, ChatModel, EscalationOutcome, ToolCaller
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.views import escalation_view
from relay_support_agents.llm.types import Role
from relay_support_agents.mcp_server.services.tickets import EscalationReason

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
SYSTEM = f"{PROMPT}\n{SPOTLIGHT_RULE}\n"
MAX_TOKENS = 1500
MAX_ROUNDS = 5
MAX_SUMMARY = 2000
AI_LABEL = "[AI-generated summary: check it against the order records before acting]\n"
FALLBACK_REPLY = "A person on our team will follow up with you here."
ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"reply": {"type": "string"}},
    "required": ["reply"],
}
SPEC = LoopSpec(Role.ESCALATION, SYSTEM, ANSWER_SCHEMA, MAX_TOKENS, MAX_ROUNDS)


def labeled(summary: object) -> str:
    """The model's summary under the AI-generated label, within the tool's length limit."""
    return (AI_LABEL + str(summary or "").strip())[:MAX_SUMMARY]


@dataclass(frozen=True)
class TicketRules:
    """Wraps the agent's tools: `escalate_to_human` gets code's reason, key and label."""

    inner: ToolCaller
    case: CaseState
    reason: EscalationReason

    def definitions(self) -> tuple[Tool, ...]:
        return self.inner.definitions()

    async def call(self, name: str, arguments: Mapping[str, Any]) -> str:
        if name == "escalate_to_human":
            arguments = {
                **arguments,
                "reason_code": self.reason.value,
                "summary": labeled(arguments.get("summary")),
                "idempotency_key": code_key(self.case, "escalation"),
            }
        return await self.inner.call(name, arguments)


class EscalationLlmAgent:
    """The Escalation agent on a chat model."""

    def __init__(self, model: ChatModel, spec: LoopSpec = SPEC) -> None:
        self._model = model
        self._spec = spec

    async def run(self, run: AgentRun, reason: EscalationReason) -> EscalationOutcome:
        view = escalation_view(run.case, run.message, reason.value, run.window)
        tools = TicketRules(run.tools, run.case, reason)
        end = await run_loop(self._model, self._spec, view, tools)
        reply = str((end.output or {}).get("reply") or "").strip()
        return EscalationOutcome(reply=reply or FALLBACK_REPLY, cost_usd=end.cost_usd)
