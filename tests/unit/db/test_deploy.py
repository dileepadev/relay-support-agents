import pytest
from pydantic import ValidationError

from relay_support_agents.db.deploy import DeployUserSettings


def test_both_passwords_are_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RELAY_API_DB_PASSWORD", raising=False)
    monkeypatch.setenv("RELAY_MCP_DB_PASSWORD", "mcp-secret")
    with pytest.raises(ValidationError, match="relay_api_db_password"):
        DeployUserSettings()  # type: ignore[call-arg]


def test_the_passwords_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAY_API_DB_PASSWORD", "api-secret")
    monkeypatch.setenv("RELAY_MCP_DB_PASSWORD", "mcp-secret")
    settings = DeployUserSettings()  # type: ignore[call-arg]
    assert settings.relay_api_db_password.get_secret_value() == "api-secret"
    assert "api-secret" not in repr(settings)
