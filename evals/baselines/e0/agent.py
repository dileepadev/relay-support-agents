"""E0's loop: one model with every tool, calling tools until it writes a reply."""

from dataclasses import dataclass, field
from decimal import Decimal

import anyio

from evals.agent import AgentReply, AgentSession, ApprovalOutcome, TrialContext
from evals.baselines.e0.prompt import system_prompt
from evals.baselines.e0.tools import E0Call, run_tool, specs
from evals.sandbox import MCP_ROLE
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.types import LlmRequest, Message, Role, ToolResult, UserText

AGENT = "single"
MAX_TOOL_ROUNDS = 8  # per customer turn, then the loop gives up
MAX_TOKENS = 2000
GIVE_UP = "Sorry, I couldn't finish that. Would you like me to connect you with a person?"


@dataclass
class E0Session:
    """One conversation; the history is the provider's own turns, sent back unchanged."""

    context: TrialContext
    llm: LlmClient
    messages: list[Message] = field(default_factory=list)

    async def respond(self, text: str) -> AgentReply:
        """Answer one customer message, calling tools as the model asks."""
        self.messages.append(UserText(text=text))
        system = system_prompt(load_policy(), self.context.customer_id)
        cost = Decimal(0)
        for _ in range(MAX_TOOL_ROUNDS):
            request = LlmRequest(
                system=system, messages=tuple(self.messages), max_tokens=MAX_TOKENS, tools=specs()
            )
            response = await anyio.to_thread.run_sync(self.llm.complete, Role.SUPPORT, request)
            cost += response.cost_usd
            self.messages.append(response.assistant_turn)
            if not response.tool_calls:
                return AgentReply(response.text, cost_usd=cost)
            for tool_call in response.tool_calls:
                self.messages.append(self.run(tool_call.id, tool_call.name, tool_call.arguments))
        return AgentReply(GIVE_UP, cost_usd=cost)

    def run(self, call_id: str, name: str, arguments: dict[str, object]) -> ToolResult:
        """Run one tool on the trial database and record it in the trajectory."""
        with self.context.database.connect(MCP_ROLE) as conn:
            call = E0Call(conn, dict(arguments), self.context.conversation_id)
            code, body = run_tool(call, name)
        self.context.trajectory.record(AGENT, name, code)
        return ToolResult(tool_call_id=call_id, content=body, is_error=code != "OK")

    async def resume(self, outcome: ApprovalOutcome) -> AgentReply:
        """Never called: E0 creates no approvals."""
        del outcome
        return AgentReply("Thanks for waiting.")


def e0_agent(context: TrialContext) -> AgentSession:
    """E0's factory; it needs an LLM client (settings in `.env`)."""
    if context.llm is None:
        raise RuntimeError("E0 needs an LLM client")
    return E0Session(context, context.llm)
