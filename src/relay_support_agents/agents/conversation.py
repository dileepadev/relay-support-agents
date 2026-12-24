"""One conversation's turns through the graph, with the per-turn time budget (§8.4).

`respond` runs a customer message; `resume` runs a wake-up event (a specialist's decision,
the approval SLA, a verified one-time code). An approval token goes in through the
runtime context for that run only, so it is never written to a checkpoint.
"""

import logging
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, cast

import anyio
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from relay_support_agents.agents.metering import TurnUsage, UsageMeter
from relay_support_agents.agents.orchestrator import (
    GraphDeps,
    TurnState,
    case_of,
    code_ticket,
    dump,
)
from relay_support_agents.agents.resume import Resume
from relay_support_agents.agents.state import Line, Speaker
from relay_support_agents.config import AgentMode
from relay_support_agents.mcp_server.services.tickets import EscalationReason

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnReply:
    """What the customer sees, and what traces and evals record about the turn."""

    text: str
    agents: tuple[str, ...]
    asks_confirmation: bool
    cost_usd: Decimal
    usage: TurnUsage = field(default_factory=dict)


class Conversation:
    """Runs turns for one conversation; state lives in the checkpointer, keyed by its ID."""

    def __init__(
        self,
        graph: CompiledStateGraph[TurnState, GraphDeps, TurnState, TurnState],
        deps: GraphDeps,
        meter: UsageMeter | None = None,
    ) -> None:
        self.graph = graph
        self.deps = deps
        self.meter = meter  # the meter the agents' model goes through, if any
        self.config: RunnableConfig = {"configurable": {"thread_id": deps.conversation_id}}

    async def respond(self, text: str) -> TurnReply:
        """One customer message; past the time budget, a ticket and a fixed message."""
        return await self.run({"message": text, "resume": None}, self.deps)

    async def resume(self, event: Resume, approval_token: str | None = None) -> TurnReply:
        """A wake-up event; the reply goes to the same conversation."""
        deps = replace(self.deps, approval_token=approval_token)
        return await self.run({"message": "", "resume": event.as_state()}, deps)

    async def run(self, given: TurnState, deps: GraphDeps) -> TurnReply:
        try:
            with anyio.fail_after(deps.budgets.turn_seconds):
                state: dict[str, Any] = await self.graph.ainvoke(given, self.config, context=deps)
        except TimeoutError:
            return await self.timed_out()
        single = deps.agent_mode == AgentMode.SINGLE  # one agent: no agent path to grade
        return TurnReply(
            text=state["reply"],
            agents=() if single else tuple(state.get("agents", [])),
            asks_confirmation=bool(state.get("asks_confirmation")),
            cost_usd=Decimal(state.get("cost", "0")),
            usage=self.log_usage(),
        )

    def log_usage(self) -> TurnUsage:
        """The turn's tokens and cache-hit rate per role, logged for traces."""
        usage = self.meter.take() if self.meter else {}
        for role, used in sorted(usage.items()):
            logger.info(
                "turn usage",
                extra={
                    "event": "turn.usage",
                    "conversation_id": self.deps.conversation_id,
                    "role": role,
                    "calls": used.calls,
                    "prompt_tokens": used.prompt_tokens,
                    "output_tokens": used.output_tokens,
                    "cache_hit_rate": round(used.cache_hit_rate, 3),
                },
            )
        return usage

    async def timed_out(self) -> TurnReply:
        logger.warning("turn timed out", extra={"event": "turn.timeout"})
        snapshot = await self.graph.aget_state(self.config)
        case = case_of(cast(TurnState, snapshot.values))
        text, case = await code_ticket(self.deps, case, EscalationReason.BUDGET_EXHAUSTED)
        line = Line(speaker=Speaker.ASSISTANT, text=text)
        case = case.model_copy(update={"transcript": (*case.transcript, line)})
        await self.graph.aupdate_state(
            self.config, {"case": dump(case), "reply": text}, as_node="finish"
        )
        return TurnReply(text, (), False, Decimal(0), self.log_usage())
