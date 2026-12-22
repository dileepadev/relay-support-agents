"""E0's prompt and tool definitions (no database, no model)."""

from evals.baselines.e0.prompt import system_prompt
from evals.baselines.e0.tools import TOOLS, specs
from evals.scenario import TOOLS as CATALOG
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.anthropic_adapter import check_strict_schema


def test_e0_has_the_same_twelve_tool_names_as_the_mcp_server() -> None:
    assert set(TOOLS) == set(CATALOG)


def test_e0_tool_schemas_are_strict_and_take_customer_id() -> None:
    public = {"get_product_reviews", "search_help_center"}
    for spec in specs():
        check_strict_schema(spec.input_schema, spec.name)
        has_customer = "customer_id" in spec.input_schema["properties"]
        assert has_customer is (spec.name not in public), spec.name


def test_the_prompt_carries_the_policy_and_the_customer() -> None:
    prompt = system_prompt(load_policy(), "C-101")
    assert "C-101" in prompt
    assert "USD 50.00" in prompt
    assert "30 days of delivery" in prompt
    assert "placed or paid" in prompt
