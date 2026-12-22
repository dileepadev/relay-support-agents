"""The scenario schema and the reference checks."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from evals.scenario import ScenarioError, customer_for, load_scenario, load_suite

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
CATEGORIES = {"happy", "policy_edge", "escalation"}


def test_every_scenario_names_its_intent_first_and_a_category() -> None:
    for scenario in load_suite():
        assert scenario.tags[0] in INTENTS, scenario.id
        assert CATEGORIES & set(scenario.tags), scenario.id
