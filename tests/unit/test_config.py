from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from relay_support_agents.config import AgentMode, Settings

ENV_EXAMPLE = Path(__file__).parents[2] / ".env.example"

VALID_ENV = {
    "DATABASE_URL": "postgresql://user:pw@localhost:5432/relay_support_agents",
    "MCP_URL": "http://localhost:8001/mcp",
    "MCP_RATE_LIMIT_PER_MINUTE": "60",
    "AGENT_MODE": "multi",
    "ROUTER_MODEL": "router-model",
    "SUPPORT_MODEL": "support-model",
    "ACTIONS_MODEL": "actions-model",
    "ESCALATION_MODEL": "escalation-model",
    "MAX_TOOL_CALLS_PER_TURN": "12",
    "MAX_TOOL_CALLS_PER_CONVERSATION": "40",
    "MAX_HANDOFFS_PER_TURN": "4",
    "MAX_TURN_SECONDS": "60",
    "APPROVAL_LEAD_MINUTES": "30",
    "CONTEXT_COMPACT_TURNS": "8",
    "CONTEXT_COMPACT_TOKENS": "20000",
    "MAX_COST_PER_CONVERSATION_USD": "0.50",
    "DAILY_BUDGET_USD": "10",
    "WRITE_TOOLS_ENABLED": "true",
    "AGENT_ENABLED": "true",
    "MAX_MESSAGE_CHARS": "2000",
    "CHAT_RATE_LIMIT_PER_MINUTE": "10",
    "INJECTION_SCORE_THRESHOLD": "0.6",
    "MAX_REPLY_CHARS": "1200",
    "LLM_MODE": "replay",
    "LLM_TIMEOUT_SECONDS": "60",
    "LLM_MAX_RETRIES": "2",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for key, value in VALID_ENV.items():
        monkeypatch.setenv(key, value)
    return VALID_ENV


def make_settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_read_from_environment(env: dict[str, str]) -> None:
    settings = make_settings()

    assert settings.agent_mode is AgentMode.MULTI
    assert settings.router_model == "router-model"
    assert settings.max_cost_per_conversation_usd == Decimal("0.50")
    assert settings.write_tools_enabled is True


@pytest.mark.parametrize(
    "missing",
    ["ROUTER_MODEL", "MAX_HANDOFFS_PER_TURN", "AGENT_ENABLED", "LLM_MODE", "LLM_TIMEOUT_SECONDS"],
)
def test_model_ids_limits_and_switches_have_no_defaults(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.delenv(missing)

    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.parametrize(
    ("key", "value"),
    [("MAX_TOOL_CALLS_PER_TURN", "0"), ("DAILY_BUDGET_USD", "-1"), ("AGENT_MODE", "solo")],
)
def test_invalid_values_are_rejected(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(key, value)

    with pytest.raises(ValidationError):
        make_settings()


def test_settings_are_immutable(env: dict[str, str]) -> None:
    settings = make_settings()

    with pytest.raises(ValidationError):
        settings.agent_enabled = False


def test_env_example_lists_every_setting() -> None:
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    documented = {line.split("=", 1)[0] for line in lines if "=" in line and line[0] != "#"}

    assert {name.upper() for name in Settings.model_fields} <= documented
