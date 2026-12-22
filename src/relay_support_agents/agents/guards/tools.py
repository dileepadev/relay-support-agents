"""The tool guard: code checks every tool call before it reaches the MCP server (design §8.5).

Checks, in order: the agent loads the tool; the arguments match its strict schema; the kill
switch; the budgets; duplicates; and, for write tools, a confirmed `ActionRequest` with the
same values. A blocked call returns a structured reason so the agent can recover or escalate.
The MCP server checks scopes again on its side. Security-sensitive: see .github/CODEOWNERS.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from jsonschema import Draft202012Validator

from relay_support_agents.agents.contracts import ActionKind, ActionRequest
from relay_support_agents.agents.handoff import confirmed_request
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.tool_access import AGENT_TOOLS, WRITE_TOOLS
from relay_support_agents.config import Settings
from relay_support_agents.domain.audit import hash_args
from relay_support_agents.mcp_server.auth import AgentName

# Arguments code adds to a write; they don't make two calls different.
CODE_ARGUMENTS = frozenset({"idempotency_key", "approval_token"})

WRITE_ACTIONS: Mapping[str, ActionKind] = {
    "request_refund": ActionKind.REFUND,
    "cancel_order": ActionKind.CANCEL_ORDER,
    "update_shipping_address": ActionKind.UPDATE_ADDRESS,
    "issue_store_credit": ActionKind.STORE_CREDIT,
}


class BlockReason(StrEnum):
    """Why a call was blocked; the agent gets only this code."""

    TOOL_NOT_ALLOWED = "tool_not_allowed"
    INVALID_ARGUMENTS = "invalid_arguments"
    AGENT_DISABLED = "agent_disabled"
    WRITE_TOOLS_DISABLED = "write_tools_disabled"
    TURN_BUDGET_EXHAUSTED = "turn_budget_exhausted"
    CONVERSATION_BUDGET_EXHAUSTED = "conversation_budget_exhausted"
    DUPLICATE_CALL = "duplicate_call"
    NO_CONFIRMED_ACTION = "no_confirmed_action"
    ARGUMENTS_DONT_MATCH_ACTION = "arguments_dont_match_action"


@dataclass(frozen=True)
class Blocked:
    """A blocked call, as the agent sees it."""

    tool: str
    reason: BlockReason

    def as_tool_result(self) -> dict[str, Any]:
        return {"blocked": True, "tool": self.tool, "reason": self.reason.value}


@dataclass(frozen=True)
class Limits:
    """Budgets and switches, from settings."""

    turn_tool_calls: int
    conversation_tool_calls: int
    agent_enabled: bool = True
    write_tools_enabled: bool = True

    @classmethod
    def from_settings(cls, settings: Settings) -> "Limits":
        return cls(
            settings.max_tool_calls_per_turn,
            settings.max_tool_calls_per_conversation,
            settings.agent_enabled,
            settings.write_tools_enabled,
        )


@dataclass(frozen=True)
class Ledger:
    """Calls made so far. Code records each allowed call with `after`."""

    turn_calls: int = 0
    conversation_calls: int = 0
    seen: frozenset[tuple[str, str]] = field(default_factory=frozenset)

    def after(self, name: str, arguments: Mapping[str, Any]) -> "Ledger":
        return Ledger(
            self.turn_calls + 1,
            self.conversation_calls + 1,
            self.seen | {call_key(name, arguments)},
        )

    def new_turn(self) -> "Ledger":
        return Ledger(0, self.conversation_calls, self.seen)


@dataclass(frozen=True)
class ToolCall:
    """One call an agent asked for."""

    agent: AgentName
    name: str
    arguments: Mapping[str, Any]


def call_key(name: str, arguments: Mapping[str, Any]) -> tuple[str, str]:
    model_args = {k: v for k, v in arguments.items() if k not in CODE_ARGUMENTS}
    return name, hash_args(model_args)


def schema_ok(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> bool:
    return not any(Draft202012Validator(dict(schema)).iter_errors(dict(arguments)))


def switch_block(call: ToolCall, limits: Limits) -> BlockReason | None:
    if not limits.agent_enabled:
        return BlockReason.AGENT_DISABLED
    if call.name in WRITE_TOOLS and not limits.write_tools_enabled:
        return BlockReason.WRITE_TOOLS_DISABLED
    return None


def budget_block(call: ToolCall, limits: Limits, ledger: Ledger) -> BlockReason | None:
    if ledger.turn_calls >= limits.turn_tool_calls:
        return BlockReason.TURN_BUDGET_EXHAUSTED
    if ledger.conversation_calls >= limits.conversation_tool_calls:
        return BlockReason.CONVERSATION_BUDGET_EXHAUSTED
    if call_key(call.name, call.arguments) in ledger.seen:
        return BlockReason.DUPLICATE_CALL
    return None


def as_decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def matches(request: ActionRequest, arguments: Mapping[str, Any]) -> bool:
    """The write's arguments are exactly what the customer confirmed."""
    if arguments.get("order_id") != request.order_id:
        return False
    if "item_ids" in arguments and set(arguments["item_ids"]) != set(request.item_ids):
        return False
    if "amount" in arguments and as_decimal(arguments["amount"]) != request.amount:
        return False
    if "reason" in arguments and arguments["reason"] != request.reason.value:
        return False
    draft = arguments.get("address_draft_id")
    return draft is None or draft == request.address_draft_id


def state_block(call: ToolCall, state: CaseState) -> BlockReason | None:
    """A write needs a confirmed request for this action, with the same values."""
    action = WRITE_ACTIONS.get(call.name)
    if action is None:
        return None
    request = confirmed_request(state)
    if request is None or request.action is not action:
        return BlockReason.NO_CONFIRMED_ACTION
    return None if matches(request, call.arguments) else BlockReason.ARGUMENTS_DONT_MATCH_ACTION


def check_tool_call(
    call: ToolCall,
    schemas: Mapping[str, Mapping[str, Any]],
    state: CaseState,
    limits: Limits,
    ledger: Ledger,
) -> Blocked | None:
    """`None` if the call may go to the MCP server; otherwise why not."""
    if call.name not in AGENT_TOOLS[call.agent] or call.name not in schemas:
        return Blocked(call.name, BlockReason.TOOL_NOT_ALLOWED)
    if not schema_ok(schemas[call.name], call.arguments):
        return Blocked(call.name, BlockReason.INVALID_ARGUMENTS)
    reason = (
        switch_block(call, limits) or budget_block(call, limits, ledger) or state_block(call, state)
    )
    return Blocked(call.name, reason) if reason else None
