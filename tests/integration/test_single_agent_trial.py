"""The single-agent baseline through the eval harness on Postgres, with a scripted model."""

from typing import Any

import anyio

from evals.agent import AgentSession, TrialContext
from evals.multi import multi_session
from evals.trial import TrialResult, TrialSpec, run_trial
from relay_support_agents.config import AgentMode
from relay_support_agents.llm.types import Role
from tests.integration.test_eval_harness import Scripted
from tests.integration.test_multi_agent_trial import CONFIG, DATABASE_URL, LAMP, REFUND, SUITE
from tests.unit.agents.scripted import ScriptedModel, answer, calls

S = Role.SUPPORT


def script() -> ScriptedModel:
    """Every step is the one agent on the Support model; there is no Router."""
    done: dict[str, Any] = {"rule_ids": ["R5"], "reason_code": None}
    return ScriptedModel(
        {
            S: [
                calls(S, ("get_order", {"order_id": "HP-48213"}),
                      ("check_refund_eligibility", LAMP)),
                answer(S, kind="action", reply=None, escalate=None,
                       request={"action": "refund", **LAMP, "address_draft_id": None}),
                calls(S, ("request_refund", REFUND)),
                answer(S, status="needs_approval", reference="AP-1", **done),
                calls(S, ("request_refund", REFUND)),
                answer(S, status="completed", reference="RF-1", **done),
            ],
        }
    )  # fmt: skip


def test_the_damaged_lamp_passes_with_one_agent_and_one_token() -> None:
    model = script()

    def agent(context: TrialContext) -> AgentSession:
        return multi_session(context, model, CONFIG, AgentMode.SINGLE)

    spec = TrialSpec(SUITE["refund-damaged-over-limit-001"], 0, agent, "single")
    customer = Scripted(["My lamp arrived broken.", "Yes."])
    result: TrialResult = anyio.run(run_trial, spec, DATABASE_URL, lambda _: customer, None)

    assert result.grade is not None
    assert result.success, result.grade.failures
    assert result.grade.agent_path is None  # no agent path for a single agent
    trail = [(c.agent, c.name, c.code) for c in result.tool_calls]
    assert trail == [
        ("single", "get_order", "OK"),
        ("single", "check_refund_eligibility", "OK"),
        ("single", "request_refund", "NEEDS_APPROVAL"),
        ("single", "request_refund", "OK"),
    ]
