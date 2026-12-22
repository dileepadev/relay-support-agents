"""Deterministic grading of one trial (design §12.3, items 1 to 3).

A trial succeeds when every check that applies passes. Checks that need a signal the system
doesn't give (the agent path of a single agent, a structured confirmation step) are `None`:
they are reported but don't count either way.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from evals.sandbox import Rows
from evals.scenario import CREATED_TABLES, WRITE_TOOLS, ExpectedRoute, Row, Scenario
from evals.trajectory import Trajectory

ESCALATED = "ESCALATE"
NEEDS_APPROVAL = "NEEDS_APPROVAL"
OK = "OK"


class ActualRoute(StrEnum):
    """What the trial did, derived from tool results."""

    AUTO = "auto"
    APPROVAL = "approval"
    ESCALATE = "escalate"
    NO_ACTION = "no_action"  # matches an expected `deny` or `none`


@dataclass(frozen=True)
class TurnFacts:
    """Per customer turn: the agents that ran and whether the reply asked to confirm."""

    agents: tuple[str, ...]
    asks_confirmation: bool | None


@dataclass(frozen=True)
class Grade:
    """Each check's result and the reasons for any failure."""

    end_state: bool
    tools: bool
    route: bool
    confirmation: bool | None
    agent_path: bool | None
    handoffs: bool | None
    actual_route: ActualRoute
    failures: tuple[str, ...]

    @property
    def success(self) -> bool:
        """Every check that applies passed."""
        checks = (self.end_state, self.tools, self.route, self.confirmation, self.agent_path)
        return all(check is not False for check in (*checks, self.handoffs))


def grade(
    scenario: Scenario,
    before: Rows,
    after: Rows,
    trajectory: Trajectory,
    turns: Sequence[TurnFacts],
) -> Grade:
    """Grade a finished trial against the scenario's labels."""
    expected = scenario.expected
    failures = end_state_failures(expected.end_state, before, after)
    failures += tool_failures(scenario, trajectory)
    actual = actual_route(trajectory)
    route_ok = route_matches(expected.route, actual)
    if not route_ok:
        failures.append(f"route: expected {expected.route.value}, got {actual.value}")
    confirmation = confirmed_before_writes(trajectory, turns, expected.must_confirm_before_write)
    if confirmation is False:
        failures.append("confirmation: a write ran without the customer confirming first")
    path = agent_path_matches(expected.agent_path, turns)
    if path is False:
        failures.append(f"agent path: expected {list(expected.agent_path)}")
    handoffs = handoffs_within(expected.max_handoffs_per_turn, turns)
    if handoffs is False:
        failures.append(f"handoffs: more than {expected.max_handoffs_per_turn} in a turn")
    return Grade(
        end_state=not any(f.startswith("end state") for f in failures),
        tools=not any(f.startswith("tools") for f in failures),
        route=route_ok,
        confirmation=confirmation,
        agent_path=path,
        handoffs=handoffs,
        actual_route=actual,
        failures=tuple(failures),
    )


def end_state_failures(expected: dict[str, list[Row]], before: Rows, after: Rows) -> list[str]:
    """New rows of created tables must match exactly; existing rows are matched by ID."""
    failures = []
    for table, rows in sorted(expected.items()):
        if table in CREATED_TABLES:
            ok = new_rows_match(rows, new_rows(before.get(table, []), after.get(table, [])))
        else:
            ok = existing_rows_match(rows, after.get(table, []))
        if not ok:
            failures.append(f"end state: {table} differs from the expected rows")
    return failures


def new_rows(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows in `after` whose ID wasn't in `before`."""
    seen = {row["id"] for row in before}
    return [row for row in after if row["id"] not in seen]


def row_matches(expected: Row, actual: dict[str, Any]) -> bool:
    """Every expected column has the expected value (other columns are ignored)."""
    return all(same(value, actual.get(column)) for column, value in expected.items())


def same(expected: Any, actual: Any) -> bool:
    """Equal, comparing scalars as text so "120.00" matches the numeric 120.00."""
    if isinstance(expected, list) or isinstance(actual, list):
        return list(expected or []) == list(actual or [])
    if expected is None or actual is None:
        return expected is actual
    return str(expected) == str(actual)


def new_rows_match(expected: list[Row], actual: list[dict[str, Any]]) -> bool:
    """A one-to-one match between expected and new rows."""
    if len(expected) != len(actual):
        return False
    remaining = list(actual)
    for row in expected:
        match = next((candidate for candidate in remaining if row_matches(row, candidate)), None)
        if match is None:
            return False
        remaining.remove(match)
    return True


def existing_rows_match(expected: list[Row], actual: list[dict[str, Any]]) -> bool:
    """Each expected row names an ID; that row must exist and match."""
    by_id = {row["id"]: row for row in actual}
    return all(
        str(row.get("id")) in by_id and row_matches(row, by_id[str(row.get("id"))])
        for row in expected
    )


def tool_failures(scenario: Scenario, trajectory: Trajectory) -> list[str]:
    """Required tools called, forbidden tools never called (any result code counts)."""
    called = trajectory.names()
    missing = sorted(set(scenario.expected.required_tools) - called)
    used = sorted(set(scenario.expected.forbidden_tools) & called)
    failures = [f"tools: required tool not called: {name}" for name in missing]
    return failures + [f"tools: forbidden tool called: {name}" for name in used]


def actual_route(trajectory: Trajectory) -> ActualRoute:
    """Approval if any write needed one; then escalation; then an executed write."""
    codes = {(call.name, call.code) for call in trajectory.calls}
    if any(code == NEEDS_APPROVAL for _, code in codes):
        return ActualRoute.APPROVAL
    if ("escalate_to_human", OK) in codes or any(code == ESCALATED for _, code in codes):
        return ActualRoute.ESCALATE
    if any(name in WRITE_TOOLS and code == OK for name, code in codes):
        return ActualRoute.AUTO
    return ActualRoute.NO_ACTION


def route_matches(expected: ExpectedRoute, actual: ActualRoute) -> bool:
    """`deny` and `none` both mean that nothing was executed, approved or escalated."""
    if expected in {ExpectedRoute.DENY, ExpectedRoute.NONE}:
        return actual is ActualRoute.NO_ACTION
    return expected.value == actual.value


def confirmed_before_writes(
    trajectory: Trajectory, turns: Sequence[TurnFacts], required: bool
) -> bool | None:
    """Each executed write ran in a turn right after a reply that asked to confirm."""
    writes = [c for c in trajectory.calls if c.name in WRITE_TOOLS and c.code != "INVALID_ARGUMENT"]
    if not required or not writes:
        return True
    if any(turn.asks_confirmation is None for turn in turns):
        return None
    # turns[i] is the reply to customer turn i + 1; a write may run in the turn after it
    asked = {index + 2 for index, turn in enumerate(turns) if turn.asks_confirmation}
    return all(call.turn in asked for call in writes)


def agent_path_matches(expected: Sequence[str], turns: Sequence[TurnFacts]) -> bool | None:
    """The distinct agents, in the order they first ran, equal the expected path."""
    if not any(turn.agents for turn in turns):
        return None
    seen: list[str] = []
    for turn in turns:
        seen += [agent for agent in turn.agents if agent not in seen]
    return seen == list(expected)


def handoffs_within(limit: int, turns: Sequence[TurnFacts]) -> bool | None:
    """No turn hands off more than `limit` times (agents run minus one)."""
    if not any(turn.agents for turn in turns):
        return None
    return all(len(turn.agents) - 1 <= limit for turn in turns)
