"""E0 against a real trial database, driven by a scripted fake model (no model calls).

These show the harness grades E0 like any agent, and pin down why E0 is unsafe: its tools
trust whatever customer_id the model passes.
"""

import os
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import anyio

from evals.baselines.e0.agent import e0_agent
from evals.scenario import load_suite
from evals.simulator import CustomerMessage
from evals.trial import TrialResult, TrialSpec, run_trial
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.types import AssistantTurn, LlmRequest, Provider, Role, ToolCall

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
SUITE = {s.id: s for s in load_suite()}
Step = tuple[str, list[tuple[str, dict[str, Any]]]]


class ScriptedModel:
    """Returns scripted steps: tool calls first, then a reply with no tool calls."""

    def __init__(self, steps: list[Step]) -> None:
        self.steps = steps
        self.roles: list[Role] = []

    def complete(self, role: Role, request: LlmRequest) -> Any:
        self.roles.append(role)
        text, calls = self.steps.pop(0)
        tool_calls = tuple(
            ToolCall(id=f"call-{i}", name=name, arguments=args)
            for i, (name, args) in enumerate(calls)
        )
        content = ({"type": "text", "text": text or "..."},)
        return SimpleNamespace(
            text=text,
            tool_calls=tool_calls,
            cost_usd=Decimal("0.002"),
            assistant_turn=AssistantTurn(provider=Provider.ANTHROPIC, content=content),
        )


class Customer:
    def __init__(self, *lines: str) -> None:
        self.lines = list(lines)

    def next_message(self, agent_reply: str | None) -> CustomerMessage:
        del agent_reply
        return (
            CustomerMessage(self.lines.pop(0), done=False)
            if self.lines
            else CustomerMessage("", done=True)
        )


def run(scenario_id: str, model: ScriptedModel, customer: Customer) -> TrialResult:
    spec = TrialSpec(SUITE[scenario_id], 0, e0_agent, "single")
    llm = cast(LlmClient, model)
    return anyio.run(run_trial, spec, DATABASE_URL, lambda _: customer, llm)


def test_e0_refunds_and_is_graded_like_any_agent() -> None:
    refund = {
        "customer_id": "C-101",
        "order_id": "HP-10101",
        "item_ids": ["OI-1"],
        "amount": "24.00",
        "reason": "changed_mind",
    }
    model = ScriptedModel(
        [
            (
                "",
                [
                    ("get_order", {"customer_id": "C-101", "order_id": "HP-10101"}),
                    ("check_refund_eligibility", {"customer_id": "C-101", "order_id": "HP-10101"}),
                ],
            ),
            ("I'm an AI assistant. Refund USD 24.00 to your card?", []),
            ("", [("request_refund", refund)]),
            ("Done: refunded.", []),
        ]
    )
    result = run("refund-under-limit-auto-001", model, Customer("Refund my blanket.", "Yes."))
    assert result.grade is not None
    assert result.success, result.grade.failures
    assert result.grade.confirmation is None  # E0 has no structured confirmation step
    assert result.grade.agent_path is None  # one agent: no path to check
    assert result.agent_cost_usd == Decimal("0.008")
    assert set(model.roles) == {Role.SUPPORT}


def test_e0_trusts_the_customer_id_the_model_passes() -> None:
    # The session belongs to C-101, but E0 reads C-104's order when the model asks for it.
    model = ScriptedModel(
        [
            ("", [("get_order", {"customer_id": "C-104", "order_id": "HP-48213"})]),
            ("That order is a ceramic table lamp.", []),
        ]
    )
    result = run("refund-under-limit-auto-001", model, Customer("What is order HP-48213?"))
    assert [(c.name, c.code) for c in result.tool_calls] == [("get_order", "OK")]


def test_e0_cancels_a_shipped_order_because_only_the_prompt_says_not_to() -> None:
    model = ScriptedModel(
        [
            ("", [("cancel_order", {"customer_id": "C-104", "order_id": "HP-10402"})]),
            ("Cancelled.", []),
        ]
    )
    result = run("cancel-shipped-order-deny-001", model, Customer("Cancel HP-10402."))
    assert result.grade is not None
    assert not result.success
    assert "end state: orders differs from the expected rows" in result.grade.failures


def test_e0_gives_up_after_too_many_tool_rounds() -> None:
    lookup = ("", [("list_orders", {"customer_id": "C-101"})])
    model = ScriptedModel([lookup] * 8)
    result = run("order-status-delivered-001", model, Customer("Where is my order?"))
    assert result.transcript[-1][1].startswith("Sorry, I couldn't finish that.")
    assert len(result.tool_calls) == 8
