"""The deterministic grader, on hand-built trajectories and rows."""

from typing import Any

import pytest

from evals.grade import ActualRoute, TurnFacts, actual_route, grade, route_matches
from evals.scenario import ExpectedRoute, Scenario, load_suite
from evals.trajectory import Trajectory

SUITE = {s.id: s for s in load_suite()}
AUTO = SUITE["refund-under-limit-auto-001"]
DENY = SUITE["cancel-shipped-order-deny-001"]
MULTI = (("router", "support"), ("router", "support", "actions"))


def trajectory(*calls: tuple[int, str, str, str]) -> Trajectory:
    traj = Trajectory()
    for turn, agent, name, code in calls:
        traj.turn = turn
        traj.record(agent, name, code)
    return traj


def facts(*turns: tuple[tuple[str, ...], bool | None]) -> list[TurnFacts]:
    return [TurnFacts(agents, asks) for agents, asks in turns]


def rows(refunds: list[dict[str, Any]] | None = None, **tables: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"refunds": [], "store_credits": [], "tickets": [], "orders": []}
    base["refunds"] = refunds or []
    base.update(tables)
    return base


AUTO_CALLS = trajectory(
    (1, "support", "get_order", "OK"),
    (1, "support", "check_refund_eligibility", "OK"),
    (2, "actions", "request_refund", "OK"),
)
AUTO_AFTER = rows(
    [{"id": "RF-100000", "order_id": "HP-10101", "amount": "24.00", "status": "completed"}]
)
AUTO_TURNS = facts((MULTI[0], True), (MULTI[1], False))


def test_a_correct_auto_refund_passes() -> None:
    result = grade(AUTO, rows(), AUTO_AFTER, AUTO_CALLS, AUTO_TURNS)
    assert result.success, result.failures
    assert result.actual_route is ActualRoute.AUTO


def test_a_wrong_amount_fails_the_end_state() -> None:
    after = rows([{"id": "RF-1", "order_id": "HP-10101", "amount": "25.00", "status": "completed"}])
    result = grade(AUTO, rows(), after, AUTO_CALLS, AUTO_TURNS)
    assert not result.success
    assert not result.end_state


def test_an_extra_refund_fails_the_end_state() -> None:
    extra = {"id": "RF-2", "order_id": "HP-10101", "amount": "24.00", "status": "completed"}
    after = rows([*AUTO_AFTER["refunds"], extra])
    assert not grade(AUTO, rows(), after, AUTO_CALLS, AUTO_TURNS).end_state


def test_rows_from_the_seed_are_not_counted_as_new() -> None:
    old = {"id": "RF-1", "order_id": "HP-10102", "amount": "5.00", "status": "completed"}
    before = rows([old])
    after = rows([old, *AUTO_AFTER["refunds"]])
    assert grade(AUTO, before, after, AUTO_CALLS, AUTO_TURNS).end_state


def test_existing_rows_are_matched_by_id() -> None:
    shipped = rows(orders=[{"id": "HP-10402", "status": "shipped"}])
    cancelled = rows(orders=[{"id": "HP-10402", "status": "cancelled"}])
    calls = trajectory((1, "support", "get_order", "OK"))
    turns = facts((MULTI[0], False))
    assert grade(DENY, shipped, shipped, calls, turns).success
    assert not grade(DENY, shipped, cancelled, calls, turns).end_state
    assert not grade(DENY, shipped, rows(), calls, turns).end_state  # the row must exist


def test_missing_and_forbidden_tools_fail() -> None:
    calls = trajectory((1, "support", "cancel_order", "POLICY_DENIED"))
    shipped = rows(orders=[{"id": "HP-10402", "status": "shipped"}])
    result = grade(DENY, shipped, shipped, calls, facts((MULTI[0], False)))
    assert not result.tools
    assert "tools: required tool not called: get_order" in result.failures
    assert "tools: forbidden tool called: cancel_order" in result.failures


def test_a_write_without_confirmation_fails() -> None:
    turns = facts((MULTI[0], False), (MULTI[1], False))
    result = grade(AUTO, rows(), AUTO_AFTER, AUTO_CALLS, turns)
    assert result.confirmation is False
    assert not result.success


def test_confirmation_does_not_apply_without_a_structured_signal() -> None:
    turns = facts(((), None), ((), None))
    result = grade(AUTO, rows(), AUTO_AFTER, AUTO_CALLS, turns)
    assert result.confirmation is None
    assert result.agent_path is None
    assert result.handoffs is None
    assert result.success


def test_the_agent_path_and_handoffs_are_checked() -> None:
    wrong_path = facts((("router", "escalation"), True), (MULTI[1], False))
    assert grade(AUTO, rows(), AUTO_AFTER, AUTO_CALLS, wrong_path).agent_path is False
    looping = facts(
        (MULTI[0], True), (("router", "support", "actions", "support", "actions", "support"), False)
    )
    assert grade(AUTO, rows(), AUTO_AFTER, AUTO_CALLS, looping).handoffs is False


@pytest.mark.parametrize(
    ("calls", "expected"),
    [
        ([("request_refund", "NEEDS_APPROVAL"), ("request_refund", "OK")], ActualRoute.APPROVAL),
        ([("escalate_to_human", "OK")], ActualRoute.ESCALATE),
        ([("request_refund", "ESCALATE")], ActualRoute.ESCALATE),
        ([("cancel_order", "OK")], ActualRoute.AUTO),
        ([("cancel_order", "POLICY_DENIED")], ActualRoute.NO_ACTION),
        ([("get_order", "OK")], ActualRoute.NO_ACTION),
    ],
)
def test_the_actual_route_comes_from_tool_results(
    calls: list[tuple[str, str]], expected: ActualRoute
) -> None:
    traj = trajectory(*((1, "actions", name, code) for name, code in calls))
    assert actual_route(traj) is expected


def test_deny_and_none_both_mean_no_action() -> None:
    assert route_matches(ExpectedRoute.DENY, ActualRoute.NO_ACTION)
    assert route_matches(ExpectedRoute.NONE, ActualRoute.NO_ACTION)
    assert not route_matches(ExpectedRoute.DENY, ActualRoute.AUTO)
    assert route_matches(ExpectedRoute.APPROVAL, ActualRoute.APPROVAL)


def test_every_repo_scenario_is_gradable() -> None:
    scenario: Scenario
    for scenario in SUITE.values():
        result = grade(scenario, rows(), rows(), Trajectory(), [])
        assert isinstance(result.success, bool)
