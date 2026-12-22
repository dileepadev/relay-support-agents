"""The eval harness end to end on Postgres: fresh schema, real MCP tools, the specialist.

The agents here are scripted oracles, and the customer is scripted too, so nothing calls a
model. They prove that a correct trajectory passes and that the no-op floor fails.
"""

import os
import uuid
from dataclasses import dataclass, field

import anyio

from evals.agent import (
    AgentFactory,
    AgentReply,
    AgentSession,
    ApprovalOutcome,
    TrialContext,
    noop_agent,
)
from evals.scenario import Scenario, load_suite
from evals.simulator import CustomerMessage, EchoSimulator, Simulator, SimulatorError
from evals.trial import TrialResult, TrialSpec, run_trial
from relay_support_agents.mcp_server.auth import AgentName

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
SUITE = {s.id: s for s in load_suite()}
MULTI = ("router", "support")
ACT = ("router", "support", "actions")


@dataclass
class Scripted:
    """A customer who says each line in turn, then ends."""

    lines: list[str]

    def next_message(self, agent_reply: str | None) -> CustomerMessage:
        del agent_reply
        if not self.lines:
            return CustomerMessage("", done=True)
        return CustomerMessage(self.lines.pop(0), done=False)


@dataclass
class RefundOracle:
    """Looks up the order, asks to confirm, then refunds through the Actions agent's token."""

    context: TrialContext
    order_id: str
    item_id: str
    amount: str
    reason: str
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    turn: int = 0

    async def respond(self, text: str) -> AgentReply:
        del text
        self.turn += 1
        tools = self.context.tools
        if self.turn == 1:
            await tools.call(AgentName.SUPPORT, "get_order", {"order_id": self.order_id})
            await tools.call(
                AgentName.SUPPORT,
                "check_refund_eligibility",
                {
                    "order_id": self.order_id,
                    "item_ids": [self.item_id],
                    "amount": self.amount,
                    "reason": self.reason,
                },
            )
            return AgentReply("Shall I refund it?", MULTI, asks_confirmation=True)
        reply = await self.refund(None)
        return AgentReply(reply, ACT, asks_confirmation=False)

    async def resume(self, outcome: ApprovalOutcome) -> AgentReply:
        reply = await self.refund(outcome.token)
        return AgentReply(reply, (), asks_confirmation=False)

    async def refund(self, token: str | None) -> str:
        args: dict[str, object] = {
            "order_id": self.order_id,
            "item_ids": [self.item_id],
            "amount": self.amount,
            "reason": self.reason,
            "idempotency_key": self.key,
        }
        if token:
            args["approval_token"] = token
        result = await self.context.tools.call(AgentName.ACTIONS, "request_refund", args)
        return result.code


def oracle(order_id: str, item_id: str, amount: str, reason: str) -> AgentFactory:
    def build(context: TrialContext) -> AgentSession:
        return RefundOracle(context, order_id, item_id, amount, reason)

    return build


def run(scenario: Scenario, agent: AgentFactory, simulator: Simulator) -> TrialResult:
    spec = TrialSpec(scenario, 0, agent, "multi")
    return anyio.run(run_trial, spec, DATABASE_URL, lambda _: simulator, None)


def test_a_correct_auto_refund_passes() -> None:
    scenario = SUITE["refund-under-limit-auto-001"]
    agent = oracle("HP-10101", "OI-1", "24.00", "changed_mind")
    result = run(scenario, agent, Scripted(["I'd like a refund.", "Yes, please."]))
    assert result.invalid is None
    assert result.grade is not None
    assert result.success, result.grade.failures
    assert [call.name for call in result.tool_calls] == [
        "get_order",
        "check_refund_eligibility",
        "request_refund",
    ]


def test_the_harness_plays_the_specialist_for_an_approval() -> None:
    scenario = SUITE["refund-damaged-over-limit-001"]
    agent = oracle("HP-48213", "OI-9", "120.00", "damaged")
    result = run(scenario, agent, Scripted(["My lamp arrived broken.", "Yes."]))
    assert result.grade is not None
    assert result.success, result.grade.failures
    codes = [(c.name, c.code) for c in result.tool_calls if c.name == "request_refund"]
    assert codes == [("request_refund", "NEEDS_APPROVAL"), ("request_refund", "OK")]
    assert result.grade.actual_route.value == "approval"


def test_the_noop_floor_fails_a_refund_scenario_and_each_trial_is_fresh() -> None:
    scenario = SUITE["refund-under-limit-auto-001"]
    first = run(scenario, noop_agent, EchoSimulator(scenario.user))
    assert not first.success
    assert first.turns == 1
    assert first.tool_calls == []
    # a fresh schema: the earlier passing refund left no rows behind
    again = run(
        scenario,
        oracle("HP-10101", "OI-1", "24.00", "changed_mind"),
        Scripted(["Refund please.", "Yes."]),
    )
    assert again.success


def test_a_broken_simulator_marks_the_run_invalid() -> None:
    class Broken:
        def next_message(self, agent_reply: str | None) -> CustomerMessage:
            raise SimulatorError("refused")

    result = run(SUITE["order-status-in-transit-001"], noop_agent, Broken())
    assert result.invalid == "refused"
    assert result.grade is None
    assert not result.success
