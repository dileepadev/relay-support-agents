"""The kill switches, the budget cap and spend recording in the graph (#45), scripted models."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import anyio
from langgraph.checkpoint.memory import InMemorySaver

from relay_support_agents.agents.contracts import ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.notices import WRITES_OFF
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import Agents, SupportOutcome
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.agents.wiring import GraphConfig
from relay_support_agents.api.switches import SwitchCache, effective
from relay_support_agents.domain.switches import SwitchState
from relay_support_agents.llm.types import Role
from relay_support_agents.mcp_server.services.tickets import EscalationReason
from tests.unit.agents.scripted import (
    REQUEST,
    FakePort,
    ScriptedModel,
    StubActions,
    StubSupport,
    agents,
    answer,
    make_deps,
    route,
)

S = Role.SUPPORT
REPLY: dict[str, Any] = {"kind": "reply", "request": None, "escalate": None}
DONE = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))


def writes_off(deps: GraphDeps) -> GraphDeps:
    tools = replace(deps.budgets.tools, write_tools_enabled=False)
    return replace(deps, budgets=replace(deps.budgets, tools=tools))


def converse(deps: GraphDeps, *messages: str) -> list[TurnReply]:
    conversation = Conversation(build_graph(InMemorySaver()), deps)

    async def run() -> list[TurnReply]:
        return [await conversation.respond(m) for m in messages]

    return anyio.run(run)


def action_deps(port: FakePort, actions: StubActions) -> GraphDeps:
    model = ScriptedModel({Role.ROUTER: [route("support"), route("support")]})
    support = StubSupport([SupportOutcome(request=REQUEST)])
    return make_deps(model, agents(support, actions=actions), port)


# --- write tools off ---------------------------------------------------------------------------


def test_write_tools_off_turns_the_action_into_a_ticket_without_a_card() -> None:
    port, actions = FakePort(), StubActions(DONE)
    [reply] = converse(writes_off(action_deps(port, actions)), "Please refund the blanket.")
    assert not reply.asks_confirmation
    assert "TK-100001" in reply.text
    assert actions.requests == []
    names = [name for _, name, _ in port.calls]
    assert names == ["get_order", "check_refund_eligibility", "escalate_to_human"]
    ticket = port.calls[-1][2]
    assert ticket["reason_code"] == EscalationReason.OTHER.value


def test_a_card_confirmed_after_the_switch_went_off_does_not_run() -> None:
    port, actions = FakePort(), StubActions(DONE)
    deps = action_deps(port, actions)
    conversation = Conversation(build_graph(InMemorySaver()), deps)

    async def run() -> tuple[TurnReply, TurnReply]:
        card = await conversation.respond("Please refund the blanket.")
        conversation.deps = writes_off(deps)  # a lead flips the switch while the card is up
        return card, await conversation.respond("yes")

    card, after = anyio.run(run)
    assert card.asks_confirmation
    assert actions.requests == []
    assert "TK-100001" in after.text


def test_with_switches_keeps_off_from_either_place_and_adds_the_notice() -> None:
    deps = make_deps(ScriptedModel({}), agents(StubSupport([])))
    config = GraphConfig(deps.budgets, deps.input_limits, 10, ("harborandpine.example",), 1200,
                         deps.window)  # fmt: skip
    off = config.with_switches(True, False, None)
    assert not off.budgets.tools.write_tools_enabled
    assert off.operator_notices == (WRITES_OFF,)
    settings_off = replace(config, budgets=writes_off(deps).budgets)  # WRITE_TOOLS_ENABLED=false
    assert not settings_off.with_switches(True, True, None).budgets.tools.write_tools_enabled
    on = config.with_switches(True, True, None)
    assert on.budgets.tools.write_tools_enabled
    assert on.operator_notices == ()
    stopped = config.with_switches(False, True, EscalationReason.BUDGET_EXHAUSTED)
    assert not stopped.budgets.tools.agent_enabled
    assert stopped.agents_off is EscalationReason.BUDGET_EXHAUSTED
    no_agents = replace(config.budgets.tools, agent_enabled=False)  # AGENT_ENABLED=false
    settings_stopped = replace(config, budgets=replace(config.budgets, tools=no_agents))
    assert settings_stopped.with_switches(True, True, None).agents_off is EscalationReason.OTHER


# --- the agents off, or over budget --------------------------------------------------------------


def test_agents_off_open_a_ticket_without_calling_a_model() -> None:
    model, port = ScriptedModel({}), FakePort()
    deps = replace(make_deps(model, agents(StubSupport([])), port),
                   agents_off=EscalationReason.BUDGET_EXHAUSTED)  # fmt: skip
    [reply] = converse(deps, "Where is my order?")
    assert "TK-100001" in reply.text
    assert model.requests == []
    assert [name for _, name, _ in port.calls] == ["escalate_to_human"]
    assert port.calls[0][2]["reason_code"] == "budget_exhausted"


def test_the_budget_cap_stops_the_agents_and_the_agent_switch_wins() -> None:
    def state(agent: bool, spent: str) -> SwitchState:
        return SwitchState(agent, True, Decimal(spent))

    budget = Decimal("10")
    assert effective(state(True, "9.99"), budget).agents_off is None
    capped = effective(state(True, "10.00"), budget)
    assert capped.agents_off is EscalationReason.BUDGET_EXHAUSTED
    assert not capped.agent_enabled
    assert capped.over_budget
    assert effective(state(False, "10.00"), budget).agents_off is EscalationReason.OTHER


# --- spend ---------------------------------------------------------------------------------------


def test_each_turn_s_cost_is_added_to_the_spend() -> None:
    spent: list[tuple[str, Decimal]] = []
    model = ScriptedModel({Role.ROUTER: [route("support", "order_status")],
                           S: [answer(S, reply="It was delivered.", **REPLY)]})  # fmt: skip
    meter = UsageMeter(model)  # as in the API: every agent's calls go through it
    team = Agents(SupportLlmAgent(meter), EscalationLlmAgent(meter), StubActions(DONE))
    deps = replace(make_deps(model, team), model=meter,
                   record_spend=lambda c, cost: spent.append((c, cost)))  # fmt: skip
    conversation = Conversation(build_graph(InMemorySaver()), deps, meter)
    reply = anyio.run(conversation.respond, "Where is HP-10101?")
    assert reply.cost_usd == Decimal("0.003")  # router 0.001 + support 0.002
    assert spent == [("CV-1", Decimal("0.003"))]


def test_a_turn_that_costs_nothing_records_nothing() -> None:
    spent: list[tuple[str, Decimal]] = []
    deps = replace(make_deps(ScriptedModel({}), agents(StubSupport([]))),
                   agents_off=EscalationReason.OTHER,
                   record_spend=lambda c, cost: spent.append((c, cost)))  # fmt: skip
    conversation = Conversation(build_graph(InMemorySaver()), deps, UsageMeter(deps.model))
    anyio.run(conversation.respond, "Hello?")
    assert spent == []


# --- the 10-second cache -------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def test_a_change_reaches_another_instance_within_ten_seconds() -> None:
    stored = [SwitchState(True, True, Decimal(0))]
    reads: list[int] = []

    def read() -> SwitchState:
        reads.append(1)
        return stored[0]

    clock = Clock()
    cache = SwitchCache(read, clock)
    assert cache.current().write_tools_enabled
    stored[0] = SwitchState(True, False, Decimal(0))  # another instance flips it
    clock.now += timedelta(seconds=9)
    assert cache.current().write_tools_enabled  # still cached
    clock.now += timedelta(seconds=1)
    assert not cache.current().write_tools_enabled  # at 10 s, read again
    assert len(reads) == 2


def test_the_instance_that_changed_it_reads_again_at_once() -> None:
    stored = [SwitchState(True, True, Decimal(0))]
    cache = SwitchCache(lambda: stored[0], Clock())
    cache.current()
    stored[0] = SwitchState(True, False, Decimal(0))
    cache.invalidate()
    assert not cache.current().write_tools_enabled
