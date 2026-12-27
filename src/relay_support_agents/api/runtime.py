"""Runs a conversation's turns for the API: per-agent MCP clients, the graph, the model.

Each request opens the agents' MCP clients for the session's customer and conversation
(fresh per-agent tokens, pinned tools) and runs one turn on the shared graph, whose state
is checkpointed in Postgres. Tool activity is reported as it happens, for the SSE stream.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, cast

import anyio
import httpx2
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from mcp_types import Tool

from relay_support_agents.agents.conversation import Conversation
from relay_support_agents.agents.mcp_client import (
    AgentMcpClient,
    McpEndpoint,
    Session,
    ToolNotAllowedError,
    ToolReply,
    open_agent_client,
)
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.orchestrator import GraphDeps, TurnState, case_of, dump
from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.tokens import AgentTokens
from relay_support_agents.agents.wiring import Connect, GraphConfig, Team, Who, graph_deps
from relay_support_agents.api.notify import LastTurn
from relay_support_agents.api.switches import SwitchCache, effective
from relay_support_agents.llm.scripted import ScriptedChatModel
from relay_support_agents.mcp_server.auth import AgentName

Activity = Callable[[AgentName, str], Awaitable[None]]
Graph = CompiledStateGraph[TurnState, GraphDeps, TurnState, TurnState]
API_AGENTS = (AgentName.SUPPORT, AgentName.ACTIONS, AgentName.ESCALATION)
NOT_ALLOWED = "TOOL_NOT_ALLOWED"


def mcp_unreachable(error: BaseException) -> bool:
    """Whether a turn failed because the MCP server couldn't be reached (#55)."""
    if isinstance(error, httpx2.TransportError):
        return True
    if isinstance(error, BaseExceptionGroup):
        return any(mcp_unreachable(inner) for inner in error.exceptions)
    return isinstance(error.__cause__, httpx2.TransportError)


async def no_activity(agent: AgentName, tool: str) -> None:
    """Default: nobody is listening."""


class ApiToolPort:
    """The agents' MCP clients; reports each call (agent and tool name only) as it starts."""

    def __init__(self, clients: Mapping[AgentName, AgentMcpClient], activity: Activity) -> None:
        self._clients = clients
        self._activity = activity

    def tools(self, agent: AgentName) -> tuple[Tool, ...]:
        return self._clients[agent].tools

    async def call(self, agent: AgentName, name: str, arguments: dict[str, Any]) -> ToolReply:
        await self._activity(agent, name)
        try:
            return await self._clients[agent].call(name, arguments)
        except ToolNotAllowedError:
            return ToolReply(code=NOT_ALLOWED, text="{}", is_error=True, data={})


@dataclass
class ModelSource:
    """The model for a conversation: the shared client, or the persona's script (demo)."""

    shared: ChatModel | None
    scripts: Callable[[str], ScriptedChatModel] | None = None
    playing: dict[str, ScriptedChatModel] = field(default_factory=dict)

    def for_conversation(self, who: Who) -> ChatModel:
        if self.shared is not None:
            return self.shared
        if self.scripts is None:
            raise RuntimeError("no model configured")
        if who.conversation_id not in self.playing:  # one script run per conversation
            self.playing[who.conversation_id] = self.scripts(who.customer_id)
        return self.playing[who.conversation_id]


@dataclass(frozen=True)
class Runtime:
    """What every turn needs; built once at startup."""

    graph: Graph
    config: GraphConfig
    endpoint: McpEndpoint
    tokens: AgentTokens
    connect: Connect
    models: ModelSource
    switches: SwitchCache | None = None
    daily_budget_usd: Decimal | None = None

    async def turn_config(self) -> GraphConfig:
        """The settings with the database switches and the budget cap on top (cached 10 s)."""
        if self.switches is None or self.daily_budget_usd is None:
            return self.config
        state = await anyio.to_thread.run_sync(self.switches.current)
        now = effective(state, self.daily_budget_usd)
        return self.config.with_switches(now.agent_enabled, now.write_tools_enabled, now.agents_off)

    async def case(self, who: Who) -> CaseState | None:
        """The checkpointed case, without opening any MCP client."""
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": who.conversation_id}})
        values = cast(TurnState, snapshot.values)
        return case_of(values) if values.get("case") else None

    async def last_turn(self, who: Who) -> LastTurn | None:
        """The last saved turn's wake-up approval, reply and receipt reference."""
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": who.conversation_id}})
        values = cast(TurnState, snapshot.values)
        if "reply" not in values:
            return None
        result = values.get("result") or {}
        return LastTurn(values.get("resumed_approval"), values["reply"], result.get("reference"))

    async def forget(self, conversation_id: str) -> None:
        """Delete the conversation's checkpoints: its transcript and case (privacy, #46)."""
        saver = self.graph.checkpointer
        if isinstance(saver, BaseCheckpointSaver):
            await saver.adelete_thread(conversation_id)
        self.models.playing.pop(conversation_id, None)

    async def add_address_draft(self, who: Who, draft_id: str) -> None:
        """Record a draft ID in the case without opening MCP clients or calling a model."""
        case = await self.case(who) or CaseState(
            conversation_id=who.conversation_id, customer_id=who.customer_id
        )
        update = {"address_drafts": case.address_drafts | {draft_id}}
        config: RunnableConfig = {"configurable": {"thread_id": who.conversation_id}}
        await self.graph.aupdate_state(
            config, {"case": dump(case.model_copy(update=update))}, as_node="finish"
        )

    @asynccontextmanager
    async def conversation(
        self, who: Who, activity: Activity = no_activity
    ) -> AsyncIterator[Conversation]:
        """A conversation with its agents' MCP clients open for this request."""
        session = Session(who.customer_id, who.conversation_id)
        config = await self.turn_config()
        async with AsyncExitStack() as stack:
            clients = {
                agent: await stack.enter_async_context(
                    open_agent_client(agent, session, self.tokens, self.endpoint)
                )
                for agent in API_AGENTS
            }
            meter = UsageMeter(self.models.for_conversation(who))
            port = ApiToolPort(clients, activity)
            deps = graph_deps(who, Team.multi(meter), port, config, self.connect)
            yield Conversation(self.graph, deps, meter)
