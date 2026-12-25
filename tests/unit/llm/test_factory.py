"""The client is built from settings; replay mode needs no key and never calls out."""

from pathlib import Path

import pytest

from relay_support_agents.config import Settings
from relay_support_agents.llm.factory import build_llm_client, role_models, transport_for
from relay_support_agents.llm.transport import (
    AnthropicTransport,
    CachingTransport,
    OpenAiTransport,
    RecordingTransport,
    ReplayTransport,
)
from relay_support_agents.llm.types import Provider, Role
from tests.unit.llm.samples import REQUEST

ROOT = Path(__file__).parents[3]
ENV = {
    "DATABASE_URL": "postgresql://user:pw@localhost:5432/db",
    "MCP_URL": "http://localhost:8001/mcp",
    "MCP_RATE_LIMIT_PER_MINUTE": "60",
    "AGENT_MODE": "multi",
    "ROUTER_MODEL": "claude-haiku-5-5",
    "SUPPORT_MODEL": "claude-opus-5-5",
    "ACTIONS_MODEL": "claude-sonnet-5-5",
    "ESCALATION_MODEL": "claude-sonnet-5-5",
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
    "LLM_TIMEOUT_SECONDS": "30",
    "LLM_MAX_RETRIES": "2",
    "LLM_RECORDINGS_DIR": str(ROOT / "tests" / "recordings"),
    "PRICING_FILE": str(ROOT / "config" / "pricing.yaml"),
}


def settings_with(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> Settings:
    for key, value in {**ENV, **overrides}.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_replay_mode_answers_from_recordings(monkeypatch: pytest.MonkeyPatch) -> None:
    client = build_llm_client(settings_with(monkeypatch))

    response = client.complete(Role.SUPPORT, REQUEST)

    assert response.tool_calls[0].name == "get_order"


def test_optional_roles_and_fallbacks_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_with(
        monkeypatch, SUPPORT_FALLBACK_MODEL="claude-sonnet-5-5", JUDGE_MODEL="claude-sonnet-5-5"
    )

    roles = role_models(settings)

    assert roles[Role.SUPPORT].fallback == "claude-sonnet-5-5"
    assert roles[Role.JUDGE].primary == "claude-sonnet-5-5"
    assert Role.SIMULATOR not in roles


def test_simulator_role_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    roles = role_models(settings_with(monkeypatch, SIMULATOR_MODEL="simulator-model"))

    assert roles[Role.SIMULATOR].primary == "simulator-model"


def test_each_mode_picks_its_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    replay = settings_with(monkeypatch)
    live = settings_with(monkeypatch, LLM_MODE="live", ANTHROPIC_API_KEY="k", OPENAI_API_KEY="k")
    record = settings_with(monkeypatch, LLM_MODE="record")
    cached = settings_with(monkeypatch, LLM_MODE="cached", ANTHROPIC_API_KEY="k")

    assert isinstance(transport_for(replay, Provider.ANTHROPIC), ReplayTransport)
    assert isinstance(transport_for(live, Provider.ANTHROPIC), AnthropicTransport)
    assert isinstance(transport_for(live, Provider.OPENAI), OpenAiTransport)
    assert isinstance(transport_for(record, Provider.OPENAI), RecordingTransport)
    assert isinstance(transport_for(cached, Provider.ANTHROPIC), CachingTransport)


def test_scripted_mode_never_builds_a_provider_client(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_with(monkeypatch, LLM_MODE="scripted", ANTHROPIC_API_KEY="sk-not-used")
    with pytest.raises(ValueError, match="scripted"):
        transport_for(settings, Provider.ANTHROPIC)


def test_a_local_model_uses_the_configured_server(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_with(
        monkeypatch, LLM_MODE="live", OLLAMA_BASE_URL="http://gpu-box:11434/v1"
    )

    transport = transport_for(settings, Provider.OLLAMA)

    assert isinstance(transport, OpenAiTransport)
    assert transport.provider is Provider.OLLAMA
    assert str(transport.client.base_url) == "http://gpu-box:11434/v1/"


def test_an_empty_fallback_line_means_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    roles = role_models(settings_with(monkeypatch, ROUTER_FALLBACK_MODEL=""))

    assert roles[Role.ROUTER].fallback is None
