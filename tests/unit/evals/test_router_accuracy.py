"""The router accuracy runner, scored with a scripted Router (no network, no cost)."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import anyio
import pytest

from evals.router.accuracy import (
    OpenState,
    RouterTurn,
    accuracy,
    case_for,
    load_turns,
    render,
    score,
    write_report,
)
from relay_support_agents.agents.contracts import Intent, NextAgent
from relay_support_agents.agents.views import open_state
from relay_support_agents.llm.types import Role
from tests.unit.agents.scripted import ScriptedModel, route


def turn(turn_id: str, next_: str, intent: str, state: str = "none") -> RouterTurn:
    return RouterTurn(
        id=turn_id,
        message="where is my order?",
        open_state=OpenState(state),
        next=NextAgent(next_),
        intent=Intent(intent),
    )


def test_the_labeled_turns_load_and_cover_both_routes_and_every_open_state() -> None:
    turns = load_turns().turns
    assert len(turns) >= 40
    assert {t.next for t in turns} == {NextAgent.SUPPORT, NextAgent.ESCALATION}
    assert {t.open_state for t in turns} == set(OpenState)


def test_duplicate_turn_ids_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "turns.yaml"
    row = "{id: a, message: hi, open_state: none, next: support, intent: other}"
    path.write_text(f"version: t\nturns:\n  - {row}\n  - {row}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_turns(path)


@pytest.mark.parametrize(
    ("state", "shown"),
    [
        ("none", "Nothing pending."),
        ("confirmation", "Waiting for the customer to confirm an action."),
        ("approval", "Waiting for a specialist to decide approval AP-1."),
        ("escalated", "Handed to a person (ticket T-1)."),
    ],
)
def test_each_open_state_is_what_the_router_sees(state: str, shown: str) -> None:
    assert open_state(case_for(turn("t", "support", "other", state))) == shown


def test_scoring_counts_route_and_intent_separately() -> None:
    turns = [
        turn("a", "support", "order_status"),
        turn("b", "escalation", "human_requested"),
        turn("c", "support", "refund"),
        turn("d", "support", "cancel_order"),
    ]
    model = ScriptedModel(
        {
            Role.ROUTER: [
                route("support", "order_status"),
                route("escalation", "human_requested", "human_requested"),
                route("support", "cancel_order"),  # right route, wrong intent
                route("escalation", "cancel_order", "stuck"),  # wrong route
            ]
        }
    )
    scored = anyio.run(score, model, turns)
    result = accuracy(scored)
    assert (result.turns, result.handoff, result.intent) == (4, 0.75, 0.75)
    assert result.cost_usd == Decimal("0.0040")
    assert not result.meets_target
    report = render("t", "scripted", scored)
    assert "Handoff accuracy: 0.750 (below the v1 target of 0.95)" in report
    assert "| c | support / refund | support / cancel_order (classified_intent) |" in report
    assert "| a |" not in report


def test_a_failed_router_counts_as_an_escalation() -> None:
    invalid = route("support", "order_status").model_copy(update={"text": "{"})
    model = ScriptedModel({Role.ROUTER: [invalid]})
    scored = anyio.run(score, model, [turn("a", "support", "order_status")])
    assert scored[0].decision.next is NextAgent.ESCALATION
    assert accuracy(scored).handoff == 0.0


def test_a_perfect_run_reports_no_misses(tmp_path: Path) -> None:
    model = ScriptedModel({Role.ROUTER: [route("support", "order_status")]})
    scored = anyio.run(score, model, [turn("a", "support", "order_status")])
    assert accuracy(scored).meets_target
    text = render("t", "scripted", scored)
    assert "None." in text
    path = write_report(tmp_path, text, datetime(2026, 12, 23, 9, 30, tzinfo=UTC))
    assert path.name == "router-20261223T093000Z.md"
    assert path.read_text(encoding="utf-8") == text


def test_no_turns_is_an_error() -> None:
    with pytest.raises(ValueError, match="no turns"):
        accuracy([])
