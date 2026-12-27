"""Per-agent MCP tokens, minted by the agent API (design §8.3).

Each agent gets its own short-lived token with only its scopes (`AGENT_SCOPES`). The customer
and the conversation come from the authenticated session, never from a model. Tokens are
signed with the agent API's private key (`MCP_TOKEN_PRIVATE_KEY`, ES256); the MCP server has
only the public key (#155).
"""

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import SecretStr

from relay_support_agents.mcp_server.auth import AGENT_SCOPES, AgentName
from relay_support_agents.mcp_server.dev_tokens import DevClaims, mint_dev_token
from relay_support_agents.mcp_server.keys import load_private_key

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The current time in UTC."""
    return datetime.now(UTC)


class AgentTokens:
    """Mints a fresh 5-minute token for one agent in one customer's conversation."""

    def __init__(self, private_key: SecretStr, clock: Clock = utc_now) -> None:
        self._key = load_private_key(private_key.get_secret_value())
        self._clock = clock

    def mint(self, agent: AgentName, customer_id: str, conversation_id: str) -> str:
        """A signed token carrying exactly the agent's scopes."""
        claims = DevClaims(customer_id, agent, AGENT_SCOPES[agent], conversation_id)
        return mint_dev_token(self._key, claims, now=self._clock())
