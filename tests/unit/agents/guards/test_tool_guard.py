"""The tool guard (#23): each blocked case returns a structured reason."""

from decimal import Decimal
from typing import Any

import anyio
import pytest

from relay_support_agents.agents.contracts import ActionKind, ActionRequest
from relay_support_agents.agents.guards.tools import (
    BlockReason,
    Ledger,
    Limits,
    ToolCall,
    check_tool_call,
    matches,
)
from relay_support_agents.agents.handoff import hold_for_confirmation
from relay_support_agents.agents.pinning import server_tools
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.templates import Reply, apply_reply
from relay_support_agents.config import Settings
from relay_support_agents.domain.models import RefundReason
from relay_support_agents.mcp_server.auth import AgentName
from tests.unit.test_config import VALID_ENV

SCHEMAS = {tool.name: tool.input_schema for tool in anyio.run(server_tools)}
LIMITS = Limits(turn_tool_calls=12, conversation_tool_calls=40)
STATE = CaseState(conversation_id="CV-1", customer_id="C-101")
KEY = "k" * 32
REQUEST = ActionRequest(
    action=ActionKind.REFUND,
    order_id="HP-10101",
    item_ids=("OI-1",),
    amount=Decimal("24.00"),
    reason=RefundReason.CHANGED_MIND,
)
REFUND_ARGS: dict[str, Any] = {
    "order_id": "HP-10101",
    "item_ids": ["OI-1"],
    "amount": "24.00",
    "reason": "changed_mind",
    "idempotency_key": KEY,
}


def confirmed(request: ActionRequest = REQUEST) -> CaseState:
    return apply_reply(hold_for_confirmation(STATE, request), Reply.YES)


def blocked(
    call: tuple[AgentName, str, dict[str, Any]],
    state: CaseState = STATE,
    limits: Limits = LIMITS,
    ledger: Ledger | None = None,
) -> BlockReason | None:
    result = check_tool_call(ToolCall(*call), SCHEMAS, state, limits, ledger or Ledger())
    return result.reason if result else None


def test_a_read_within_budget_is_allowed() -> None:
    assert blocked((AgentName.SUPPORT, "get_order", {"order_id": "HP-10101"})) is None


@pytest.mark.parametrize(
    ("agent", "name"),
    [
        (AgentName.SUPPORT, "request_refund"),
        (AgentName.ROUTER, "get_order"),
        (AgentName.ESCALATION, "issue_store_credit"),
        (AgentName.ACTIONS, "get_product_reviews"),
        (AgentName.SUPPORT, "delete_everything"),
    ],
)
def test_a_tool_the_agent_does_not_load_is_blocked(agent: AgentName, name: str) -> None:
    assert blocked((agent, name, REFUND_ARGS), confirmed()) is BlockReason.TOOL_NOT_ALLOWED


@pytest.mark.parametrize(
    "arguments",
    [
        {"order_id": "48213"},
        {"order_id": "HP-10101", "customer_id": "C-102"},
        {},
    ],
)
def test_arguments_outside_the_strict_schema_are_blocked(arguments: dict[str, Any]) -> None:
    assert blocked((AgentName.SUPPORT, "get_order", arguments)) is BlockReason.INVALID_ARGUMENTS


def test_no_write_runs_without_a_confirmed_action_request() -> None:
    awaiting = hold_for_confirmation(STATE, REQUEST)
    for state in (STATE, awaiting, apply_reply(awaiting, Reply.NO)):
        reason = blocked((AgentName.ACTIONS, "request_refund", REFUND_ARGS), state)
        assert reason is BlockReason.NO_CONFIRMED_ACTION
    assert blocked((AgentName.ACTIONS, "request_refund", REFUND_ARGS), confirmed()) is None


def test_a_write_for_another_action_is_blocked() -> None:
    args = {"order_id": "HP-10101", "idempotency_key": KEY}
    reason = blocked((AgentName.ACTIONS, "cancel_order", args), confirmed())
    assert reason is BlockReason.NO_CONFIRMED_ACTION


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "24.01"},
        {"order_id": "HP-10102"},
        {"item_ids": ["OI-1", "OI-2"]},
        {"reason": "damaged"},
    ],
)
def test_a_write_must_match_what_the_customer_confirmed(change: dict[str, Any]) -> None:
    reason = blocked((AgentName.ACTIONS, "request_refund", {**REFUND_ARGS, **change}), confirmed())
    assert reason is BlockReason.ARGUMENTS_DONT_MATCH_ACTION


def test_an_address_change_must_use_the_confirmed_draft() -> None:
    request = ActionRequest(
        action=ActionKind.UPDATE_ADDRESS,
        order_id="HP-10101",
        reason=RefundReason.OTHER,
        address_draft_id="AD-100000",
    )
    args = {"order_id": "HP-10101", "address_draft_id": "AD-100001", "idempotency_key": KEY}
    state = confirmed(request)
    reason = blocked((AgentName.ACTIONS, "update_shipping_address", args), state)
    assert reason is BlockReason.ARGUMENTS_DONT_MATCH_ACTION
    args["address_draft_id"] = "AD-100000"
    assert blocked((AgentName.ACTIONS, "update_shipping_address", args), state) is None


def test_the_kill_switch_blocks_writes_but_not_escalation() -> None:
    off = Limits(12, 40, write_tools_enabled=False)
    reason = blocked((AgentName.ACTIONS, "request_refund", REFUND_ARGS), confirmed(), off)
    assert reason is BlockReason.WRITE_TOOLS_DISABLED
    ticket = {
        "reason_code": "human_requested",
        "order_ids": [],
        "summary": "x",
        "idempotency_key": KEY,
    }
    assert blocked((AgentName.ESCALATION, "escalate_to_human", ticket), STATE, off) is None


def test_the_agent_switch_blocks_everything() -> None:
    off = Limits(12, 40, agent_enabled=False)
    reason = blocked((AgentName.SUPPORT, "get_order", {"order_id": "HP-10101"}), STATE, off)
    assert reason is BlockReason.AGENT_DISABLED


def test_budgets_per_turn_and_per_conversation() -> None:
    args = {"order_id": "HP-10101"}
    turn = Ledger(turn_calls=12, conversation_calls=12)
    assert blocked((AgentName.SUPPORT, "get_order", args), ledger=turn) is (
        BlockReason.TURN_BUDGET_EXHAUSTED
    )
    conversation = Ledger(turn_calls=0, conversation_calls=40)
    assert blocked((AgentName.SUPPORT, "get_order", args), ledger=conversation) is (
        BlockReason.CONVERSATION_BUDGET_EXHAUSTED
    )


def test_the_same_call_twice_is_a_duplicate_even_with_a_new_idempotency_key() -> None:
    ledger = Ledger().after("request_refund", REFUND_ARGS)
    again = {**REFUND_ARGS, "idempotency_key": "j" * 32}
    reason = blocked((AgentName.ACTIONS, "request_refund", again), confirmed(), ledger=ledger)
    assert reason is BlockReason.DUPLICATE_CALL
    assert (
        blocked((AgentName.SUPPORT, "get_order", {"order_id": "HP-10101"}), ledger=ledger) is None
    )


def test_a_new_turn_resets_only_the_turn_count() -> None:
    ledger = Ledger().after("get_order", {"order_id": "HP-10101"}).new_turn()
    assert (ledger.turn_calls, ledger.conversation_calls) == (0, 1)
    assert blocked((AgentName.SUPPORT, "get_order", {"order_id": "HP-10101"}), ledger=ledger) is (
        BlockReason.DUPLICATE_CALL
    )


def test_a_blocked_call_is_a_structured_result() -> None:
    result = check_tool_call(
        ToolCall(AgentName.SUPPORT, "request_refund", REFUND_ARGS), SCHEMAS, STATE, LIMITS, Ledger()
    )
    assert result is not None
    assert result.as_tool_result() == {
        "blocked": True,
        "tool": "request_refund",
        "reason": "tool_not_allowed",
    }


def test_limits_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in VALID_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("WRITE_TOOLS_ENABLED", "false")
    limits = Limits.from_settings(Settings(_env_file=None))  # type: ignore[call-arg]
    assert limits == Limits(12, 40, agent_enabled=True, write_tools_enabled=False)


def test_an_unreadable_amount_never_matches() -> None:
    assert not matches(REQUEST, {**REFUND_ARGS, "amount": "twenty"})
