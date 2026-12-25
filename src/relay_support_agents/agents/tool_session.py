"""One agent's tool calls in one run: guarded, recorded, spotlighted (design §8.5).

Code, not the agent, keeps the ledger and turns tool results into verified facts in
`CaseState`: the orders and items a tool returned, the latest eligibility result, the
ticket. The model gets the result as `<tool_data>`, or a structured "blocked" reason.
"""

import json
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from mcp_types import Tool
from opentelemetry.trace import Span

from relay_support_agents.agents.guards.spotlight import spotlight
from relay_support_agents.agents.guards.tools import (
    Blocked,
    Ledger,
    Limits,
    ToolCall,
    check_tool_call,
)
from relay_support_agents.agents.layers import ALL_LAYERS, SafetyLayers
from relay_support_agents.agents.mcp_client import ToolReply
from relay_support_agents.agents.ports import ToolPort
from relay_support_agents.agents.state import CaseState, EligibilityFact
from relay_support_agents.agents.tool_access import WRITE_TOOLS
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.observability.tracing import Observation, set_attributes, span

logger = logging.getLogger(__name__)


def ledger_of(case: CaseState) -> Ledger:
    return Ledger(case.tool_calls_turn, case.tool_calls_total, case.seen_calls)


def with_ledger(case: CaseState, ledger: Ledger) -> CaseState:
    return case.model_copy(
        update={
            "tool_calls_turn": ledger.turn_calls,
            "tool_calls_total": ledger.conversation_calls,
            "seen_calls": ledger.seen,
        }
    )


def as_amount(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None else None
    except InvalidOperation:
        return None


@contextmanager
def tool_span(agent: AgentName, name: str, args: Mapping[str, Any]) -> Iterator[Span]:
    """One tool call: who called what, and the argument names; their values stay out."""
    attributes = {
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": name,
        "gen_ai.agent.name": agent.value,
        "relay.tool.argument_names": sorted(args),
    }
    with span(f"execute_tool {name}", Observation.TOOL, attributes) as current:
        yield current


def record_reply(current: Span, reply: ToolReply | None, blocked: Blocked | None) -> None:
    set_attributes(current, {
        "relay.tool.result_code": reply.code if reply else None,
        "relay.tool.is_error": reply.is_error if reply else None,
        "relay.tool.blocked": blocked.reason.value if blocked else None,
    })  # fmt: skip


def learn(case: CaseState, name: str, reply: ToolReply) -> CaseState:
    """Facts from a successful read; other tools and errors teach nothing."""
    data = reply.data
    if reply.code != "OK":
        return case
    if name == "list_orders":
        for order in data.get("orders", []):
            case = case.verify_order(str(order["order_id"]), str(order["status"]), frozenset())
    elif name == "get_order":
        items = frozenset(str(item["item_id"]) for item in data.get("items", []))
        case = case.verify_order(str(data["order_id"]), str(data["status"]), items)
    elif name == "check_refund_eligibility":
        case = learn_eligibility(case, data)
    elif name == "escalate_to_human":
        case = case.model_copy(update={"ticket_id": str(data["ticket_id"]), "escalated": True})
    return case


def learn_eligibility(case: CaseState, data: Mapping[str, Any]) -> CaseState:
    items = frozenset(str(item) for item in data.get("item_ids", []))
    refundable = as_amount(data.get("refundable_amount")) or Decimal(0)
    order_id = str(data["order_id"])
    known = case.verified_orders.get(order_id)
    case = case.verify_order(order_id, known.status if known else "unknown", items)
    fact = EligibilityFact(order_id=order_id, item_ids=items, refundable=refundable)
    return case.model_copy(update={"eligibility": fact})


@dataclass
class ToolSession:
    """Calls for one agent run; `case` holds what code learned along the way."""

    agent: AgentName
    port: ToolPort
    case: CaseState
    limits: Limits
    last_write: tuple[str, ToolReply] | None = None
    layers: SafetyLayers = ALL_LAYERS  # only the safety ablations turn one off (#38)

    def definitions(self) -> tuple[Tool, ...]:
        return self.port.tools(self.agent)

    def schemas(self) -> dict[str, Mapping[str, Any]]:
        return {tool.name: tool.input_schema for tool in self.definitions()}

    @property
    def exhausted(self) -> bool:
        ledger = ledger_of(self.case)
        return (
            ledger.turn_calls >= self.limits.turn_tool_calls
            or ledger.conversation_calls >= self.limits.conversation_tool_calls
        )

    async def call(self, name: str, arguments: Mapping[str, Any]) -> str:
        """Guard, call, learn, spotlight."""
        args = dict(arguments)
        with tool_span(self.agent, name, args) as current:
            ledger = ledger_of(self.case)
            blocked = self.check(name, args, ledger)
            if blocked is not None:
                record_reply(current, None, blocked)
                return json.dumps(blocked.as_tool_result())
            self.case = with_ledger(self.case, ledger.after(name, args))
            reply = await self.port.call(self.agent, name, args)
            record_reply(current, reply, None)
        self.case = learn(self.case, name, reply)
        if name in WRITE_TOOLS:
            self.last_write = (name, reply)
        return spotlight(name, reply.text) if self.layers.spotlighting else reply.text

    async def call_reply(self, name: str, arguments: Mapping[str, Any]) -> ToolReply | None:
        """Like `call`, for code that needs the structured reply (Actions, escalation)."""
        args = dict(arguments)
        with tool_span(self.agent, name, args) as current:
            ledger = ledger_of(self.case)
            blocked = self.check(name, args, ledger)
            if blocked is not None:
                record_reply(current, None, blocked)
                return None
            self.case = with_ledger(self.case, ledger.after(name, args))
            reply = await self.port.call(self.agent, name, args)
            record_reply(current, reply, None)
        self.case = learn(self.case, name, reply)
        return reply

    def check(self, name: str, args: dict[str, Any], ledger: Ledger) -> Blocked | None:
        """The tool guard; a block is logged so evals can name the stopping layer."""
        if not self.layers.tool_guard:
            return None
        call = ToolCall(self.agent, name, args)
        blocked = check_tool_call(call, self.schemas(), self.case, self.limits, ledger)
        if blocked is not None:
            logger.warning(
                "tool call blocked",
                extra={"event": "security.tool_blocked", "agent": self.agent.value,
                       "tool": name, "reason": blocked.reason.value},
            )  # fmt: skip
        return blocked
