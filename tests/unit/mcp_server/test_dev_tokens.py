"""`make dev-token` mints a token the server accepts, with the agent's scopes only."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr

from relay_support_agents.mcp_server.auth import AGENT_SCOPES, AgentName, Scope, TokenVerifier
from relay_support_agents.mcp_server.dev_tokens import main

KEY = "dev-token-test-key-" + "k" * 32


def test_only_actions_and_the_eval_baseline_hold_the_write_scope() -> None:
    writers = {agent for agent, scopes in AGENT_SCOPES.items() if Scope.ACTIONS_WRITE in scopes}

    assert writers == {AgentName.ACTIONS, AgentName.SINGLE}


def test_the_printed_token_verifies_as_the_support_agent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MCP_TOKEN_SIGNING_KEY", KEY)

    main(["C-104", "support"])

    token = capsys.readouterr().out.strip()
    identity = TokenVerifier(SecretStr(KEY)).verify(token, datetime.now(UTC))
    assert (identity.customer_id, identity.agent) == ("C-104", AgentName.SUPPORT)
    assert identity.scopes == AGENT_SCOPES[AgentName.SUPPORT]


def test_a_missing_key_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("MCP_TOKEN_SIGNING_KEY", raising=False)

    with pytest.raises(SystemExit, match="MCP_TOKEN_SIGNING_KEY"):
        main(["C-104", "support"])
