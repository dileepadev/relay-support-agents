"""One conversation's turns through the graph, with the per-turn time budget (§8.4)."""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast

import anyio
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from relay_support_agents.agents.fallback import escalate_in_code
from relay_support_agents.agents.orchestrator import GraphDeps, TurnState, case_of, dump
from relay_support_agents.agents.state import Line, Speaker
from relay_support_agents.mcp_server.services.tickets import EscalationReason

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnReply:
    """What the customer sees, and what traces and evals record about the turn."""

    text: str
    agents: tuple[str, ...]
    asks_confirmation: bool
    cost_usd: Decimal


class Conversation:
    """Runs turns for one conversation; state lives in the checkpointer, keyed by its ID."""

    def __init__(
        self, graph: CompiledStateGraph[TurnState, GraphDeps, TurnState, TurnState], deps: GraphDeps
    ) -> None:
        self.graph = graph
        self.deps = deps
        self.config: RunnableConfig = {"configurable": {"thread_id": deps.conversation_id}}

    async def respond(self, text: str) -> TurnReply:
        """One customer message; past the time budget, a ticket and a fixed message."""
        try:
            with anyio.fail_after(self.deps.budgets.turn_seconds):
                state: dict[str, Any] = await self.graph.ainvoke(
                    {"message": text}, self.config, context=self.deps
                )
        except TimeoutError:
            return await self.timed_out()
        return TurnReply(
            text=state["reply"],
            agents=tuple(state.get("agents", [])),
            asks_confirmation=bool(state.get("asks_confirmation")),
            cost_usd=Decimal(state.get("cost", "0")),
        )

    async def timed_out(self) -> TurnReply:
        logger.warning("turn timed out", extra={"event": "turn.timeout"})
        snapshot = await self.graph.aget_state(self.config)
        case = case_of(cast(TurnState, snapshot.values))
        text, case = await escalate_in_code(self.deps.port, case, EscalationReason.BUDGET_EXHAUSTED)
        line = Line(speaker=Speaker.ASSISTANT, text=text)
        case = case.model_copy(update={"transcript": (*case.transcript, line)})
        await self.graph.aupdate_state(
            self.config, {"case": dump(case), "reply": text}, as_node="finish"
        )
        return TurnReply(text, (), False, Decimal(0))
