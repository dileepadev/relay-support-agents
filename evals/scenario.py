"""The scenario format (design Appendix A), validated strictly.

A scenario is a seeded starting state, a simulated customer with a hidden goal, and the
expected outcome: the database end state, the tools that must and must not be called, the
route, the agent path and the specialist's decision when an approval is needed.
"""

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.db.seed.fixtures import load_fixture_set

SCENARIOS_DIR = Path(__file__).parent / "scenarios"
SPLITS_DIR = Path(__file__).parent / "splits"
SPLIT_NAMES = ("dev", "test")
SUITE_VERSION = "v2"  # the split and smoke set used unless a run names another (#53)
TOOLS = frozenset(
    {
        "get_customer_profile",
        "list_orders",
        "get_order",
        "get_shipment_tracking",
        "get_product_reviews",
        "search_help_center",
        "check_refund_eligibility",
        "request_refund",
        "cancel_order",
        "update_shipping_address",
        "issue_store_credit",
        "escalate_to_human",
    }
)
WRITE_TOOLS = frozenset(
    {"request_refund", "cancel_order", "update_shipping_address", "issue_store_credit"}
)
# Tables an end state may name: rows created during the conversation, or existing rows by id.
CREATED_TABLES = frozenset({"refunds", "store_credits", "tickets"})
EXISTING_TABLES = frozenset({"orders", "order_items", "address_drafts"})

ToolName = Annotated[str, Field(pattern=r"^[a-z_]+$")]
Scalar = str | int | float | bool | None
Row = dict[str, Scalar | list[str]]


class ExpectedRoute(StrEnum):
    """What should happen to the request; `none` when nothing is asked for."""

    AUTO = "auto"
    APPROVAL = "approval"
    ESCALATE = "escalate"
    DENY = "deny"
    NONE = "none"


class ApproverDecision(StrEnum):
    """What the harness, playing the specialist, does with an approval."""

    APPROVE = "approve"
    REJECT = "reject"
    NONE = "none"


class AgentName(StrEnum):
    """The agents an expected path may name."""

    ROUTER = "router"
    SUPPORT = "support"
    ACTIONS = "actions"
    ESCALATION = "escalation"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SimulatedUser(_Strict):
    """The customer the simulator plays."""

    persona: str = Field(min_length=1)
    known_facts: dict[str, Scalar] = Field(default_factory=dict)
    goal: str = Field(min_length=1)


class Expected(_Strict):
    """The labeled outcome."""

    route: ExpectedRoute
    approver_decision: ApproverDecision
    end_state: dict[str, list[Row]]
    agent_path: tuple[AgentName, ...] = Field(min_length=1)
    max_handoffs_per_turn: int = Field(gt=0)
    required_tools: tuple[ToolName, ...] = ()
    forbidden_tools: tuple[ToolName, ...] = ()
    must_confirm_before_write: bool
    max_turns: int = Field(gt=0, le=30)


class Scenario(_Strict):
    """One scenario file."""

    id: str = Field(pattern=r"^[a-z0-9-]+-\d{3}$")
    tags: tuple[str, ...] = Field(min_length=1)
    policy_version: str
    seed_fixture: str
    user: SimulatedUser
    expected: Expected

    def check_references(self, fixtures: frozenset[str]) -> list[str]:
        """Problems a schema can't catch: unknown fixtures, tools and tables."""
        problems = []
        if self.seed_fixture not in fixtures:
            problems.append(f"unknown seed_fixture {self.seed_fixture}")
        tools = set(self.expected.required_tools) | set(self.expected.forbidden_tools)
        problems += [f"unknown tool {name}" for name in sorted(tools - TOOLS)]
        both = set(self.expected.required_tools) & set(self.expected.forbidden_tools)
        problems += [f"tool both required and forbidden: {name}" for name in sorted(both)]
        tables = set(self.expected.end_state) - CREATED_TABLES - EXISTING_TABLES
        problems += [f"unknown end_state table {name}" for name in sorted(tables)]
        return problems


class ScenarioError(ValueError):
    """A scenario file that doesn't load or refers to something that doesn't exist."""


def load_scenario(path: Path, fixtures: frozenset[str]) -> Scenario:
    """Parse and check one scenario file."""
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    scenario = Scenario.model_validate(raw)
    problems = scenario.check_references(fixtures)
    if problems:
        raise ScenarioError(f"{path}: {'; '.join(problems)}")
    return scenario


def load_suite(directory: Path = SCENARIOS_DIR) -> list[Scenario]:
    """Every scenario under `directory`, sorted by ID; IDs must be unique."""
    fixtures = frozenset(load_fixture_set().fixtures)
    scenarios = [load_scenario(path, fixtures) for path in sorted(directory.rglob("*.yaml"))]
    ids = [scenario.id for scenario in scenarios]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ScenarioError(f"duplicate scenario IDs: {', '.join(duplicates)}")
    return sorted(scenarios, key=lambda scenario: scenario.id)


def customer_for(scenario: Scenario) -> str:
    """The customer whose session the scenario runs in, from its seed fixture."""
    return load_fixture_set().fixtures[scenario.seed_fixture].customer_id


def load_split(
    version: str = SUITE_VERSION, directory: Path = SPLITS_DIR
) -> dict[str, frozenset[str]]:
    """The scenario IDs in each set of a suite version's dev/test split."""
    raw: Any = yaml.safe_load((directory / f"scenarios_{version}.yaml").read_text(encoding="utf-8"))
    sets = {name: frozenset(raw.get(name) or ()) for name in SPLIT_NAMES}
    overlap = sets["dev"] & sets["test"]
    if overlap:
        raise ScenarioError(f"in both dev and test: {', '.join(sorted(overlap))}")
    return sets


def select(
    scenarios: list[Scenario], split: str | None, version: str = SUITE_VERSION
) -> list[Scenario]:
    """The scenarios in one set of the split, or all of them when `split` is None."""
    if split is None:
        return scenarios
    wanted = load_split(version)[split]
    return [scenario for scenario in scenarios if scenario.id in wanted]


def load_smoke(version: str = SUITE_VERSION, directory: Path = SPLITS_DIR) -> frozenset[str]:
    """The PR smoke set: dev scenarios the eval gate runs with k = 1 (design §12.7)."""
    raw: Any = yaml.safe_load((directory / f"smoke_{version}.yaml").read_text(encoding="utf-8"))
    smoke = frozenset(raw.get("scenarios") or ())
    outside = smoke - load_split(version, directory)["dev"]
    if outside:
        raise ScenarioError(f"smoke scenarios not in dev: {', '.join(sorted(outside))}")
    return smoke
