"""One conversation's turns through the graph, with the per-turn time budget (§8.4).

`respond` runs a customer message; `resume` runs a wake-up event (a specialist's decision,
the approval SLA, a verified one-time code). An approval token goes in through the
runtime context for that run only, so it is never written to a checkpoint.
"""

import json
import logging
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, cast

import anyio
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from relay_support_agents.agents.contracts import ActionResult
from relay_support_agents.agents.metering import TurnUsage, UsageMeter
from relay_support_agents.agents.orchestrator import (
    GraphDeps,
    TurnState,
    case_of,
    code_ticket,
    dump,
)
from relay_support_agents.agents.resume import Resume
from relay_support_agents.agents.state import CaseState, Line, Speaker
from relay_support_agents.agents.telemetry import end_turn, turn_span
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
    result: ActionResult | None = None  # the action this turn ran, if any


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
        """One customer message; past the time budget, a ticket and a fixed message. With the
        agents switched off (kill switch or daily cap), a ticket and no model at all."""
        if self.deps.agents_off is not None:
            return await self.ticket_in_code(self.deps.agents_off)
        return await self.run({"message": text, "resume": None}, self.deps)

    async def resume(self, event: Resume, approval_token: str | None = None) -> TurnReply:
        """A wake-up event; the reply goes to the same conversation."""
        if self.deps.agents_off is not None:
            return await self.ticket_in_code(self.deps.agents_off)
        deps = replace(self.deps, approval_token=approval_token)
        return await self.run({"message": "", "resume": event.as_state()}, deps)

    async def run(self, given: TurnState, deps: GraphDeps) -> TurnReply:
        """One turn, traced as one trace (design §8.9)."""
        with turn_span(deps.conversation_id, deps.agent_mode, given.get("resume")) as current:
            try:
                with anyio.fail_after(deps.budgets.turn_seconds):
                    state: dict[str, Any] = await self.graph.ainvoke(
                        given, self.config, context=deps
                    )
            except TimeoutError:
                return await self.timed_out()
            usage = await self.charge()
            end_turn(current, state, deps.budgets, usage)
        single = deps.agent_mode == AgentMode.SINGLE  # one agent: no agent path to grade
        return TurnReply(
            text=state["reply"],
            agents=() if single else tuple(state.get("agents", [])),
            asks_confirmation=bool(state.get("asks_confirmation")),
            cost_usd=Decimal(state.get("cost", "0")),
            usage=usage,
            result=ActionResult.model_validate_json(json.dumps(state["result"]))
            if state.get("result")
            else None,
        )

    async def charge(self) -> TurnUsage:
        """Log the turn's usage and add its cost to the conversation's and the day's spend."""
        usage = self.log_usage()
        cost = sum((used.cost_usd for used in usage.values()), Decimal(0))
        if cost > 0:
            await anyio.to_thread.run_sync(self.deps.record_spend, self.deps.conversation_id, cost)
        return usage

    def log_usage(self) -> TurnUsage:
        """The turn's tokens, cost and cache-hit rate per role, logged for CloudWatch."""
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
                    "cost_usd": str(used.cost_usd),
                    "cache_hit_rate": round(used.cache_hit_rate, 3),
                },
            )
        return usage

    async def case(self) -> CaseState | None:
        """The conversation's case as last checkpointed; None before the first turn."""
        snapshot = await self.graph.aget_state(self.config)
        values = cast(TurnState, snapshot.values)
        return case_of(values) if values.get("case") else None

    async def hand_off(self) -> TurnReply:
        """The customer pressed "Talk to a human": a ticket in code, no model involved."""
        return await self.ticket_in_code(EscalationReason.HUMAN_REQUESTED)

    async def timed_out(self) -> TurnReply:
        logger.warning("turn timed out", extra={"event": "turn.timeout"})
        return await self.ticket_in_code(EscalationReason.BUDGET_EXHAUSTED)

    async def ticket_in_code(self, reason: EscalationReason) -> TurnReply:
        case = await self.case() or CaseState(
            conversation_id=self.deps.conversation_id, customer_id=self.deps.customer_id
        )
        text, case = await code_ticket(self.deps, case, reason)
        line = Line(speaker=Speaker.ASSISTANT, text=text)
        case = case.model_copy(update={"transcript": (*case.transcript, line)})
        await self.graph.aupdate_state(
            self.config,
            {"case": dump(case), "reply": text, "resumed_approval": None},
            as_node="finish",
        )
        return TurnReply(text, (), False, Decimal(0), await self.charge())
