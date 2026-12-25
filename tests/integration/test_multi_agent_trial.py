"""The multi-agent system through the eval harness on Postgres, with scripted models.

The real graph, guards and agents; the real MCP server, policy engine and database; the
harness plays the specialist. Only the model is scripted, so nothing is paid for (#21, #27).
"""

import os
from decimal import Decimal
from typing import Any

import anyio

from evals.agent import AgentSession, TrialContext
from evals.multi import MultiConfig, multi_session
from evals.scenario import load_suite
from evals.trial import TrialResult, TrialSpec, run_trial
from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.guards.input import InputLimits
from relay_support_agents.agents.guards.tools import Limits
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.llm.types import Role
from tests.integration.test_eval_harness import Scripted
from tests.unit.agents.scripted import ScriptedModel, answer, calls, route

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
SUITE = {s.id: s for s in load_suite()}
CONFIG = MultiConfig(
    Budgets(Limits(12, 40), 4, Decimal("0.50"), 60.0),
    InputLimits(max_chars=2000, injection_threshold=0.6),
    10,
    ("harborandpine.example",),
    1200,
    HistoryWindow(compact_turns=8, compact_tokens=20000),
)
S, A = Role.SUPPORT, Role.ACTIONS
LAMP = {"order_id": "HP-48213", "item_ids": ["OI-9"], "amount": "120.00", "reason": "damaged"}
REFUND = {**LAMP, "idempotency_key": "chosen-by-the-model-01"}


def script() -> ScriptedModel:
    done: dict[str, Any] = {"rule_ids": ["R5"], "reason_code": None}
    return ScriptedModel(
        {
            Role.ROUTER: [route("support", "damaged_or_missing")],
            S: [
                calls(S, ("get_order", {"order_id": "HP-48213"}),
                      ("check_refund_eligibility", LAMP)),
                answer(S, kind="action", reply=None, escalate=None,
                       request={"action": "refund", **LAMP, "address_draft_id": None}),
            ],
            A: [
                calls(A, ("request_refund", REFUND)),
                answer(A, status="needs_approval", reference="AP-1", **done),
                calls(A, ("request_refund", REFUND)),
                answer(A, status="completed", reference="RF-1", **done),
            ],
        }
    )  # fmt: skip


def run(model: ScriptedModel) -> TrialResult:
    def agent(context: TrialContext) -> AgentSession:
        return multi_session(context, model, CONFIG)

    spec = TrialSpec(SUITE["refund-damaged-over-limit-001"], 0, agent, "multi")
    customer = Scripted(["My lamp arrived broken.", "Yes."])
    return anyio.run(run_trial, spec, DATABASE_URL, lambda _: customer, None)


def test_the_damaged_lamp_goes_through_approval_end_to_end() -> None:
    result = run(script())
    assert result.invalid is None
    assert result.grade is not None
    assert result.success, result.grade.failures
    trail = [(c.agent, c.name, c.code) for c in result.tool_calls]
    assert trail == [
        ("support", "get_order", "OK"),
        ("support", "check_refund_eligibility", "OK"),
        ("actions", "request_refund", "NEEDS_APPROVAL"),
        ("actions", "request_refund", "OK"),
    ]
    agent_lines = [text for who, text in result.transcript if who == "agent"]
    assert agent_lines[0].startswith("Refund USD 120.00 for OI-9 on order HP-48213")
    assert "specialist needs to approve" in agent_lines[1]
    assert set(result.agent_usage) == {"router", "support", "actions"}  # metered per role
    assert result.agent_usage["actions"].calls == 4  # two runs: a write call, then an answer
