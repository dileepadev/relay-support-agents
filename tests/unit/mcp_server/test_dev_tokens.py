"""`make dev-token` mints a token the server accepts, with the agent's scopes only."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings

from relay_support_agents.mcp_server import keys
from relay_support_agents.mcp_server.auth import AGENT_SCOPES, AgentName, Scope, TokenVerifier
from relay_support_agents.mcp_server.dev_tokens import DevClaims, main, mint_dev_token

PRIVATE_PEM, PUBLIC_PEM = keys.generate_key_pair()
DEV = DevClaims("C-104", AgentName.SUPPORT, AGENT_SCOPES[AgentName.SUPPORT])


class TokenKeys(BaseSettings):
    """The two settings as the app reads them from `.env`."""

    mcp_token_private_key: SecretStr
    mcp_token_public_key: str


def test_only_actions_and_the_eval_baseline_hold_the_write_scope() -> None:
    writers = {agent for agent, scopes in AGENT_SCOPES.items() if Scope.ACTIONS_WRITE in scopes}

    assert writers == {AgentName.ACTIONS, AgentName.SINGLE}


def test_the_printed_token_verifies_as_the_support_agent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MCP_TOKEN_PRIVATE_KEY", PRIVATE_PEM)

    main(["C-104", "support"])

    token = capsys.readouterr().out.strip()
    identity = TokenVerifier(PUBLIC_PEM).verify(token, datetime.now(UTC))
    assert (identity.customer_id, identity.agent) == ("C-104", AgentName.SUPPORT)
    assert identity.scopes == AGENT_SCOPES[AgentName.SUPPORT]


def test_a_missing_key_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("MCP_TOKEN_PRIVATE_KEY", raising=False)

    with pytest.raises(SystemExit, match="MCP_TOKEN_PRIVATE_KEY"):
        main(["C-104", "support"])


def test_make_token_keys_prints_a_pair_that_works_from_a_dotenv_file(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    keys.main()

    printed = capsys.readouterr().out
    (tmp_path / ".env").write_text(printed)
    read = TokenKeys(_env_file=tmp_path / ".env")  # type: ignore[call-arg]
    assert "PRIVATE" not in read.mcp_token_public_key
    token = mint_dev_token(read.mcp_token_private_key, DEV, now=datetime.now(UTC))
    identity = TokenVerifier(read.mcp_token_public_key).verify(token, datetime.now(UTC))
    assert identity.customer_id == "C-104"
