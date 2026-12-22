"""Mint tokens for development and tests. Per-agent minting in the agent API comes in #22.

`make dev-token CUSTOMER=C-104 AGENT=support` writes a 5-minute token to stdout, for trying
the local MCP server with the MCP Inspector. It is a command's output, like `gh auth token`,
and never goes to the logs.
"""

import argparse
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from relay_support_agents.mcp_server.auth import ALGORITHM, AUDIENCE, MAX_LIFETIME, AgentName, Scope


class SigningKeySettings(BaseSettings):
    """Only the signing key, so minting a dev token needs no other settings."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    mcp_token_signing_key: SecretStr | None = None


# The scopes each agent's token carries (policies/PERMISSIONS.md, "Per-agent permissions").
AGENT_SCOPES: dict[AgentName, frozenset[Scope]] = {
    AgentName.ROUTER: frozenset(),
    AgentName.SUPPORT: frozenset({Scope.ORDERS_READ, Scope.HELP_READ, Scope.ELIGIBILITY_READ}),
    AgentName.ACTIONS: frozenset({Scope.ACTIONS_WRITE, Scope.ELIGIBILITY_READ}),
    AgentName.ESCALATION: frozenset({Scope.TICKETS_WRITE, Scope.ORDERS_READ}),
    AgentName.SINGLE: frozenset(Scope),
}


@dataclass(frozen=True)
class DevClaims:
    """Who the token is for: the customer, the agent and its scopes, in a conversation."""

    customer_id: str
    agent: AgentName
    scopes: frozenset[Scope]
    conversation_id: str = "CV-1"


def mint_dev_token(
    signing_key: SecretStr, claims: DevClaims, *, now: datetime, lifetime: timedelta = MAX_LIFETIME
) -> str:
    """A signed token with the claims the MCP server expects."""
    issued = int(now.timestamp())
    payload = {
        "aud": AUDIENCE,
        "iat": issued,
        "exp": issued + int(lifetime.total_seconds()),
        "jti": uuid.uuid4().hex,
        "customer_id": claims.customer_id,
        "conversation_id": claims.conversation_id,
        "agent": claims.agent.value,
        "scopes": " ".join(sorted(scope.value for scope in claims.scopes)),
    }
    return jwt.encode(payload, signing_key.get_secret_value(), algorithm=ALGORITHM)


def main(argv: list[str] | None = None) -> None:
    """Write a dev token for one customer and agent to stdout."""
    parser = argparse.ArgumentParser(description="Mint a 5-minute MCP dev token.")
    parser.add_argument("customer_id", help='A seeded customer, e.g. "C-104".')
    parser.add_argument("agent", choices=[agent.value for agent in AgentName])
    parser.add_argument("--conversation", default="CV-1", help='Default "CV-1".')
    args = parser.parse_args(argv)
    key = SigningKeySettings().mcp_token_signing_key
    if key is None:
        raise SystemExit("MCP_TOKEN_SIGNING_KEY is not set")
    agent = AgentName(args.agent)
    claims = DevClaims(args.customer_id, agent, AGENT_SCOPES[agent], args.conversation)
    sys.stdout.write(mint_dev_token(key, claims, now=datetime.now(UTC)) + "\n")


if __name__ == "__main__":
    main()
