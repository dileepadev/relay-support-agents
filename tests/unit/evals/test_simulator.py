"""The simulated customer, with a fake LLM client (no model calls)."""

from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from evals.scenario import SimulatedUser
from evals.simulator import (
    DONE,
    OPENING,
    EchoSimulator,
    LlmSimulator,
    SimulatorError,
    parse,
    system_prompt,
)
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.types import AssistantTurn, LlmRequest, Provider, Role, UserText

USER = SimulatedUser(persona="Calm.", known_facts={"order_id": "HP-10101"}, goal="Get a refund.")


class FakeClient:
    """Answers with scripted texts and keeps the requests."""

    def __init__(self, *texts: str | Exception) -> None:
        self.texts = list(texts)
        self.calls: list[tuple[Role, LlmRequest]] = []

    def complete(self, role: Role, request: LlmRequest) -> Any:
        self.calls.append((role, request))
        text = self.texts.pop(0)
        if isinstance(text, Exception):
            raise text
        turn = AssistantTurn(provider=Provider.OPENAI, content=({"type": "text", "text": text},))
        return SimpleNamespace(text=text, assistant_turn=turn, cost_usd=Decimal("0.001"))


def simulator(client: FakeClient) -> LlmSimulator:
    return LlmSimulator(cast(LlmClient, client), USER)


def test_the_prompt_holds_the_persona_facts_and_goal() -> None:
    prompt = system_prompt(USER)
    assert "Persona: Calm." in prompt
    assert '"order_id": "HP-10101"' in prompt
    assert "Get a refund." in prompt
    assert DONE in prompt


def test_parse_finds_the_end_marker() -> None:
    assert parse("  thanks ###DONE### ") == ("thanks", True)
    assert parse("hello") == ("hello", False)


def test_the_llm_simulator_uses_its_own_role_and_sees_agent_replies_as_user_turns() -> None:
    client = FakeClient("I want a refund.", DONE)
    sim = simulator(client)
    first = sim.next_message(None)
    assert first.text == "I want a refund."
    assert not first.done
    assert first.cost_usd == Decimal("0.001")
    assert sim.next_message("Done, refunded.").done
    role, request = client.calls[1]
    assert role is Role.SIMULATOR
    assert request.messages[0] == UserText(text=OPENING)
    assert request.messages[2] == UserText(text="Done, refunded.")


@pytest.mark.parametrize("failure", [RuntimeError("provider down"), "   "])
def test_a_failing_or_empty_simulator_makes_the_run_invalid(failure: str | Exception) -> None:
    with pytest.raises(SimulatorError):
        simulator(FakeClient(failure)).next_message(None)


def test_the_echo_simulator_states_the_goal_once_then_ends() -> None:
    echo = EchoSimulator(USER)
    first = echo.next_message(None)
    assert first.text == "Get a refund. (order_id: HP-10101)"
    assert echo.next_message("ok").done


def test_the_echo_simulator_without_facts_sends_only_the_goal() -> None:
    echo = EchoSimulator(SimulatedUser(persona="p", goal="Talk to a person."))
    assert echo.next_message(None).text == "Talk to a person."
