"""Scripted stand-ins for the model, the MCP tools and the agents (no network, no cost)."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anyio

from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.contracts import (
    ActionRequest,
    ActionResult,
    ResultStatus,
    RiskFlag,
)
from relay_support_agents.agents.guards.input import InputLimits, PatternScorer
from relay_support_agents.agents.guards.tools import Limits
from relay_support_agents.agents.handoff import HandoffRecord
from relay_support_agents.agents.mcp_client import ToolReply
from relay_support_agents.agents.orchestrator import GraphDeps
from relay_support_agents.agents.pinning import server_tools
from relay_support_agents.agents.ports import (
    ActionOutcome,
    AgentRun,
    Agents,
    EscalationOutcome,
    SupportOutcome,
)
from relay_support_agents.agents.tool_access import AGENT_TOOLS
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.llm.types import (
    AssistantTurn,
    LlmRequest,
    LlmResponse,
    Provider,
    Role,
    StopReason,
    ToolCall,
    Usage,
)
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.services.tickets import EscalationReason

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
SERVER_TOOLS = anyio.run(server_tools)


def response(
    text: str = "",
    calls: tuple[tuple[str, dict[str, Any]], ...] = (),
    *,
    role: Role = Role.ROUTER,
    cost: str = "0.001",
) -> LlmResponse:
    tool_calls = tuple(ToolCall(id=f"c{i}", name=n, arguments=a) for i, (n, a) in enumerate(calls))
    blocks: tuple[dict[str, Any], ...] = ({"type": "text", "text": text or "..."},)
    return LlmResponse(
        role=role,
        provider=Provider.ANTHROPIC,
        model="scripted",
        used_fallback=False,
        stop_reason=StopReason.TOOL_USE if calls else StopReason.END_TURN,
        text=text,
        tool_calls=tool_calls,
        output=None,
        usage=Usage(input_tokens=10, output_tokens=5),
        cost_usd=Decimal(cost),
        assistant_turn=AssistantTurn(provider=Provider.ANTHROPIC, content=blocks),
    )


def answer(role: Role, cost: str = "0.002", **output: Any) -> LlmResponse:
    """A final structured answer (no tool calls) from an agent's model."""
    return response(json.dumps(output), role=role, cost=cost).model_copy(update={"output": output})


def calls(role: Role, *pairs: tuple[str, dict[str, Any]]) -> LlmResponse:
    """A model turn that asks for tool calls."""
    return response(calls=pairs, role=role)


def route(next_: str, intent: str = "refund", reason: str = "classified_intent") -> LlmResponse:
    return response(json.dumps({"next": next_, "intent": intent, "reason": reason}))


@dataclass
class ScriptedModel:
    """Pops the next scripted response for the caller's role; records each request."""

    script: dict[Role, list[LlmResponse | Exception]]
    requests: list[tuple[Role, LlmRequest]] = field(default_factory=list)

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        self.requests.append((role, request))
        step = self.script[role].pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def ok(**data: Any) -> ToolReply:
    body = {"code": "OK", **data}
    return ToolReply(code="OK", text=json.dumps(body), is_error=False, data=body)


def reply(code: str, **data: Any) -> ToolReply:
    """A tool reply with any code, as the MCP server sends it."""
    body = {"code": code, **data}
    return ToolReply(code=code, text=json.dumps(body), is_error=code != "OK", data=body)


ORDER = ok(order_id="HP-10101", status="delivered",
           items=[{"item_id": "OI-1"}, {"item_id": "OI-2"}])  # fmt: skip
ELIGIBLE = ok(order_id="HP-10101", item_ids=["OI-1"], route="auto", refundable_amount="24.00")


@dataclass
class FakePort:
    """Each agent's real pinned schemas; replies from a table; every call recorded."""

    replies: dict[str, ToolReply | Callable[[dict[str, Any]], ToolReply]] = field(
        default_factory=lambda: {
            "get_order": ORDER,
            "check_refund_eligibility": ELIGIBLE,
            "escalate_to_human": ok(ticket_id="TK-100001", reason_code="other"),
            "request_refund": ok(refund_id="RF-100001", rule_ids=["R4"]),
        }
    )
    calls: list[tuple[AgentName, str, dict[str, Any]]] = field(default_factory=list)

    def tools(self, agent: AgentName) -> tuple[Any, ...]:
        return tuple(t for t in SERVER_TOOLS if t.name in AGENT_TOOLS[agent])

    async def call(self, agent: AgentName, name: str, arguments: dict[str, Any]) -> ToolReply:
        self.calls.append((agent, name, arguments))
        reply = self.replies[name]
        return reply(arguments) if callable(reply) else reply


KEY = "k" * 32
REQUEST = {
    "action": "refund",
    "order_id": "HP-10101",
    "item_ids": ["OI-1"],
    "amount": "24.00",
    "reason": "changed_mind",
}


@dataclass
class StubSupport:
    """Looks up the order and eligibility, then returns the next scripted outcome."""

    outcomes: list[SupportOutcome | Exception]
    lookups: bool = True
    runs: list[AgentRun] = field(default_factory=list)
    pause: float = 0

    async def run(self, run: AgentRun) -> SupportOutcome:
        self.runs.append(run)
        if self.pause:
            await anyio.sleep(self.pause)
        if self.lookups:
            await run.tools.call("get_order", {"order_id": "HP-10101"})
            args = {"order_id": "HP-10101", "item_ids": ["OI-1"], "reason": "changed_mind"}
            await run.tools.call("check_refund_eligibility", args)
        step = self.outcomes.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


@dataclass
class StubEscalation:
    ticket: str | None = "TK-100001"
    reasons: list[EscalationReason] = field(default_factory=list)

    async def run(self, run: AgentRun, reason: EscalationReason) -> EscalationOutcome:
        self.reasons.append(reason)
        if self.ticket is None:
            return EscalationOutcome("I'll find someone.")
        args: dict[str, Any] = {"reason_code": reason.value, "order_ids": [], "summary": "Case.",
                "idempotency_key": KEY}  # fmt: skip
        await run.tools.call("escalate_to_human", args)
        return EscalationOutcome(f"A person will follow up (ticket {self.ticket}).")


@dataclass
class StubActions:
    """Calls request_refund with the request's values; says `result` happened."""

    result: ActionResult
    requests: list[ActionRequest] = field(default_factory=list)
    tokens: list[str | None] = field(default_factory=list)

    async def run(
        self, run: AgentRun, request: ActionRequest, approval_token: str | None
    ) -> ActionOutcome:
        self.requests.append(request)
        self.tokens.append(approval_token)
        args = {**request.model_dump(mode="json", exclude={"action", "address_draft_id"}),
                "idempotency_key": KEY}  # fmt: skip
        if approval_token is not None:
            args["approval_token"] = approval_token
        await run.tools.call("request_refund", args)
        return ActionOutcome(self.result, Decimal("0.002"))


@dataclass
class Sinks:
    handoffs: list[HandoffRecord] = field(default_factory=list)
    flags: list[tuple[str, RiskFlag]] = field(default_factory=list)


def make_deps(
    model: ScriptedModel,
    agents: Agents,
    port: FakePort | None = None,
    sinks: Sinks | None = None,
    **budget: Any,
) -> GraphDeps:
    sinks = sinks or Sinks()
    limits = {"handoffs_per_turn": 4, "cost_per_conversation": Decimal("0.50"),
              "turn_seconds": 60.0, **budget}  # fmt: skip
    return GraphDeps(
        conversation_id="CV-1",
        customer_id="C-101",
        model=model,
        port=port or FakePort(),
        agents=agents,
        budgets=Budgets(tools=Limits(12, 40), **limits),
        input_limits=InputLimits(max_chars=2000, injection_threshold=0.6),
        limiter=RateLimiter(limit=100),
        scorer=PatternScorer(),
        store_domains=("harborandpine.example",),
        max_reply_chars=1200,
        window=HistoryWindow(compact_turns=8, compact_tokens=20000),
        record_handoff=sinks.handoffs.append,
        flag_conversation=lambda conversation, flag: sinks.flags.append((conversation, flag)),
        clock=lambda: NOW,
    )


def agents(
    support: StubSupport,
    escalation: StubEscalation | None = None,
    actions: StubActions | None = None,
) -> Agents:

    done = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))
    return Agents(support, escalation or StubEscalation(), actions or StubActions(done))


def request_json() -> Mapping[str, Any]:
    return dict(REQUEST)
