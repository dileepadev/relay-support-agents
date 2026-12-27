"""The MCP server starts with the public token key only (#155)."""

from datetime import UTC, datetime

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from relay_support_agents.config import Settings
from relay_support_agents.mcp_server.__main__ import build
from relay_support_agents.mcp_server.auth import AGENT_SCOPES, AgentName
from relay_support_agents.mcp_server.dev_tokens import DevClaims, mint_dev_token
from relay_support_agents.mcp_server.keys import generate_key_pair
from tests.unit.test_config import VALID_ENV

PRIVATE_PEM, PUBLIC_PEM = generate_key_pair()
SUPPORT = DevClaims("C-104", AgentName.SUPPORT, AGENT_SCOPES[AgentName.SUPPORT])
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META}}


@pytest.fixture
def mcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The MCP server's environment, as its task gets it in AWS: no private key."""
    for key, value in VALID_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MCP_TOKEN_PRIVATE_KEY", raising=False)
    monkeypatch.setenv("MCP_TOKEN_PUBLIC_KEY", PUBLIC_PEM)


@pytest.mark.usefixtures("mcp_env")
def test_the_mcp_server_starts_without_the_private_key() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.mcp_token_private_key is None

    served = build(settings)

    token = mint_dev_token(SecretStr(PRIVATE_PEM), SUPPORT, now=datetime.now(UTC))
    with TestClient(served.app, base_url="http://localhost") as client:
        response = client.post(
            "/mcp",
            json=LIST_TOOLS,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/list",
            },
        )
    assert response.status_code == 200, response.text
    assert len(response.json()["result"]["tools"]) == 12


@pytest.mark.usefixtures("mcp_env")
def test_the_mcp_server_refuses_to_start_without_the_public_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MCP_TOKEN_PUBLIC_KEY")

    with pytest.raises(SystemExit, match="MCP_TOKEN_PUBLIC_KEY"):
        build(Settings(_env_file=None))  # type: ignore[call-arg]
