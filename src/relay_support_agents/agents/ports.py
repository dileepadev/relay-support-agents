"""What the orchestrator needs from the outside: a model, tools, and the three agents.

The agents are protocols so the graph is tested with scripted ones; #25 and #27 provide the
real Support, Escalation and Actions agents.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from mcp_types import Tool

from relay_support_agents.agents.contracts import ActionRequest, ActionResult
from relay_support_agents.agents.mcp_client import ToolReply
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.llm.types import LlmRequest, LlmResponse, Role
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.mcp_server.services.tickets import EscalationReason


class ChatModel(Protocol):
    """`LlmClient` in the app; a scripted model in tests."""

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse: ...


class ToolPort(Protocol):
    """Each agent's pinned MCP tools (`McpGateway` in evals; per-agent clients in the API)."""

    def tools(self, agent: AgentName) -> tuple[Tool, ...]: ...

    async def call(self, agent: AgentName, name: str, arguments: dict[str, Any]) -> ToolReply: ...


class ToolCaller(Protocol):
    """How an agent calls its tools: through the tool guard, spotlighted (`ToolSession`)."""

    def definitions(self) -> tuple[Tool, ...]: ...

    async def call(self, name: str, arguments: Mapping[str, Any]) -> str: ...


@dataclass(frozen=True)
class AgentRun:
    """What one agent run gets: its view of the case, the message, its tools, notices.

    `notices` (operator switches, handoff rejections) reach the model as system notes;
    `window` says when the conversation history is compacted.
    """

    case: CaseState
    message: str
    tools: ToolCaller
    window: HistoryWindow
    notices: tuple[str, ...] = ()


@dataclass(frozen=True)
class SupportOutcome:
    """Exactly one of: a reply, a proposed `ActionRequest` (raw, unvalidated), an escalation."""

    reply: str | None = None
    request: Mapping[str, Any] | None = None
    escalate: EscalationReason | None = None
    cost_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class EscalationOutcome:
    """The handoff message for the customer. The ticket is what code saw the tool return."""

    reply: str
    cost_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class ActionOutcome:
    """What the Actions agent says happened. Code trusts the write tool's reply instead."""

    result: ActionResult
    cost_usd: Decimal = Decimal(0)


class SupportAgent(Protocol):
    async def run(self, run: AgentRun) -> SupportOutcome: ...


class EscalationAgent(Protocol):
    async def run(self, run: AgentRun, reason: EscalationReason) -> EscalationOutcome: ...


class ActionsAgent(Protocol):
    async def run(
        self, run: AgentRun, request: ActionRequest, approval_token: str | None
    ) -> ActionOutcome: ...


@dataclass(frozen=True)
class Agents:
    """The agents the graph runs."""

    support: SupportAgent
    escalation: EscalationAgent
    actions: ActionsAgent
    extra: Mapping[str, Any] = field(default_factory=dict)
