"""The orchestrator's spans: turns, nodes, handoffs, guard decisions and budgets (design §8.9).

A turn is one trace: a `conversation.turn` root span with a child span per graph node.
Agent nodes are `invoke_agent` spans (OpenTelemetry GenAI conventions); the model calls
and tool calls inside them nest below (`llm/client.py`, `agents/tool_session.py`).
Traces hold IDs, enums, amounts, counts and the validated handoff payloads, which by
contract carry no free text; the customer's and the agents' words stay out of them.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from opentelemetry.trace import Span

from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.metering import TurnUsage
from relay_support_agents.observability.tracing import Observation, set_attributes, span

AGENT_NODES = frozenset({"router", "support", "actions", "escalation"})


def record_next(current: Span, update: Mapping[str, Any]) -> None:
    """Where the graph goes after a node, and why it escalates, if it does."""
    set_attributes(current, {"relay.next": update.get("next"),
                             "relay.escalation": update.get("escalation")})  # fmt: skip


@contextmanager
def node_span(name: str) -> Iterator[Span]:
    if name in AGENT_NODES:
        attributes = {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": name}
        with span(f"invoke_agent {name}", Observation.AGENT, attributes) as current:
            yield current
    else:
        with span(f"node {name}", Observation.CHAIN, {"relay.node": name}) as current:
            yield current


@contextmanager
def turn_span(
    conversation_id: str, agent_mode: str, resume: Mapping[str, Any] | None
) -> Iterator[Span]:
    """The root span of a turn; the conversation is Langfuse's session."""
    attributes = {
        "langfuse.trace.name": "resume" if resume else "conversation turn",
        "langfuse.session.id": conversation_id,
        "gen_ai.conversation.id": conversation_id,
        "relay.agent_mode": agent_mode,
        "relay.resume_kind": (resume or {}).get("kind"),
        "relay.approval_id": (resume or {}).get("approval_id"),
    }
    with span("conversation.turn", Observation.CHAIN, attributes) as current:
        yield current


def end_turn(current: Span, state: Mapping[str, Any], budgets: Budgets, usage: TurnUsage) -> None:
    """What the turn did and spent, against its budgets; cost per agent role."""
    case = state.get("case") or {}
    agents = list(state.get("agents", []))
    attributes: dict[str, Any] = {
        "relay.turn": case.get("turn"),
        "relay.agents": agents,
        "relay.asks_confirmation": bool(state.get("asks_confirmation")),
        "relay.escalated": bool(case.get("escalated")),
        "relay.reply_chars": len(str(state.get("reply", ""))),
        "relay.cost_usd": Decimal(str(state.get("cost", "0"))),
        "relay.conversation.cost_usd": Decimal(str(case.get("cost_usd", "0"))),
        "relay.budget.handoffs": len(agents),
        "relay.budget.handoffs_limit": budgets.handoffs_per_turn,
        "relay.budget.tool_calls": case.get("tool_calls_turn"),
        "relay.budget.cost_limit_usd": budgets.cost_per_conversation,
    }
    for role, used in usage.items():
        attributes[f"relay.cost_by_agent.{role}"] = used.cost_usd
        attributes[f"relay.tokens_by_agent.{role}"] = used.prompt_tokens + used.output_tokens
    set_attributes(current, attributes)


@contextmanager
def handoff_span(
    source: str, target: str, contract: str, payload: Any, rejection: str | None
) -> Iterator[None]:
    """A handoff with its validated payload and the guard's verdict."""
    attributes = {
        "relay.handoff.source": source,
        "relay.handoff.target": target,
        "relay.handoff.contract": contract,
        "relay.handoff.payload": payload,
        "relay.handoff.result": "rejected" if rejection else "accepted",
        "relay.handoff.rejection": rejection,
    }
    with span(f"handoff {source} -> {target}", Observation.SPAN, attributes):
        yield


@contextmanager
def guard_span(guard: str) -> Iterator[Span]:
    """A guard check; the caller records its decision on the yielded span."""
    with span(f"guard {guard}", Observation.GUARDRAIL, {"relay.guard": guard}) as current:
        yield current
