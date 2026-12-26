"""The scenario schema and the reference checks."""

from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from evals.scenario import (
    TOOLS,
    Scenario,
    ScenarioError,
    customer_for,
    load_scenario,
    load_smoke,
    load_split,
    load_suite,
    select,
)

FIXTURES = frozenset({"customer_c101_return_window"})


def scenario_yaml(**overrides: object) -> dict[str, object]:
    expected = {
        "route": "auto",
        "approver_decision": "none",
        "end_state": {"refunds": [{"order_id": "HP-10101", "amount": "24.00"}]},
        "agent_path": ["router", "support", "actions"],
        "max_handoffs_per_turn": 4,
        "required_tools": ["request_refund"],
        "forbidden_tools": ["cancel_order"],
        "must_confirm_before_write": True,
        "max_turns": 6,
    }
    data: dict[str, object] = {
        "id": "refund-test-001",
        "tags": ["refund"],
        "policy_version": "2026-12-22",
        "seed_fixture": "customer_c101_return_window",
        "user": {"persona": "calm", "known_facts": {"order_id": "HP-10101"}, "goal": "refund"},
        "expected": expected,
    }
    for key, value in overrides.items():
        if key in expected:
            expected[key] = value
        else:
            data[key] = value
    return data


def write(tmp_path: Path, data: dict[str, object], name: str = "s.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_the_repo_suite_loads_and_names_real_customers() -> None:
    suite = load_suite()
    assert len(suite) >= 5
    assert [s.id for s in suite] == sorted(s.id for s in suite)
    assert all(customer_for(s).startswith("C-") for s in suite)


def test_a_valid_file_loads(tmp_path: Path) -> None:
    scenario = load_scenario(write(tmp_path, scenario_yaml()), FIXTURES)
    assert scenario.expected.route.value == "auto"


def test_unknown_fields_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_scenario(write(tmp_path, scenario_yaml(surprise=1)), FIXTURES)


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"seed_fixture": "nobody"}, "unknown seed_fixture"),
        ({"required_tools": ["refund_everything"]}, "unknown tool"),
        ({"forbidden_tools": ["request_refund"]}, "both required and forbidden"),
        ({"end_state": {"payments": []}}, "unknown end_state table"),
    ],
)
def test_references_are_checked(tmp_path: Path, override: dict[str, object], problem: str) -> None:
    with pytest.raises(ScenarioError, match=problem):
        load_scenario(write(tmp_path, scenario_yaml(**override)), FIXTURES)


def test_duplicate_ids_are_refused(tmp_path: Path) -> None:
    write(tmp_path, scenario_yaml(), "a.yaml")
    write(tmp_path, scenario_yaml(), "b.yaml")
    with pytest.raises(ScenarioError, match="duplicate"):
        load_suite(tmp_path)


INTENTS = {
    "order_status",
    "refund",
    "cancel_order",
    "change_address",
    "damage_claim",
    "policy_question",
    "escalation",
}
CATEGORIES = {"happy", "policy_edge", "escalation", "clarification", "multi_intent", "difficult"}


def test_every_scenario_names_its_intent_first_and_a_category() -> None:
    for scenario in load_suite():
        assert scenario.tags[0] in INTENTS, scenario.id
        assert len(CATEGORIES & set(scenario.tags)) == 1, scenario.id


def category(scenario: Scenario) -> str:
    return next(tag for tag in scenario.tags if tag in CATEGORIES)


def test_v2_has_the_design_mix() -> None:
    """Design §12.1: about 30% happy, 30% policy edges, 10% each of the other four (#53)."""
    counts = Counter(category(s) for s in load_suite())
    assert sum(counts.values()) == 84
    assert counts == {"happy": 25, "policy_edge": 25, "clarification": 9, "escalation": 9,
                      "multi_intent": 8, "difficult": 8}  # fmt: skip


def test_v2_keeps_v1_in_the_sets_it_had() -> None:
    """Design §12.1: a case never moves between dev and test, so v1 numbers stay comparable."""
    v1, v2 = load_split("v1"), load_split("v2")
    assert v1["dev"] <= v2["dev"]
    assert v1["test"] <= v2["test"]
    assert load_smoke("v2") == load_smoke("v1")


# A successful address change needs the secure address form and one-time code, which the
# harness doesn't play yet; until it does, update_shipping_address is covered only by denials.
NOT_YET_REQUIRED = {"update_shipping_address"}


def test_every_tool_is_required_by_at_least_two_scenarios() -> None:
    required = Counter(tool for s in load_suite() for tool in s.expected.required_tools)
    for tool in sorted(TOOLS - NOT_YET_REQUIRED):
        assert required[tool] >= 2, tool
    forbidden = Counter(tool for s in load_suite() for tool in s.expected.forbidden_tools)
    assert all(forbidden[tool] >= 2 for tool in NOT_YET_REQUIRED)


def test_the_split_puts_every_scenario_in_one_set_stratified_by_category() -> None:
    suite = load_suite()
    split = load_split()
    assert split["dev"] | split["test"] == {s.id for s in suite}
    for name in CATEGORIES:
        ids = {s.id for s in suite if category(s) == name}
        assert abs(len(ids & split["dev"]) - len(ids & split["test"])) <= 1, name


def test_select_returns_one_set_or_everything() -> None:
    suite = load_suite()
    assert select(suite, None) == suite
    dev = select(suite, "dev")
    assert {s.id for s in dev} == load_split()["dev"]


def test_a_case_in_both_sets_is_refused(tmp_path: Path) -> None:
    (tmp_path / "scenarios_v9.yaml").write_text("dev: [a-001]\ntest: [a-001]\n")
    with pytest.raises(ScenarioError, match="in both"):
        load_split("v9", tmp_path)
