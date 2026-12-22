"""Mint tokens for development and tests. Per-agent minting in the agent API comes in #22."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
from pydantic import SecretStr

from relay_support_agents.mcp_server.auth import ALGORITHM, AUDIENCE, MAX_LIFETIME, AgentName, Scope


@dataclass(frozen=True)
class DevClaims:
    """Who the token is for: the customer, the agent and its scopes."""

    customer_id: str
    agent: AgentName
    scopes: frozenset[Scope]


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
        "agent": claims.agent.value,
        "scopes": " ".join(sorted(scope.value for scope in claims.scopes)),
    }
    return jwt.encode(payload, signing_key.get_secret_value(), algorithm=ALGORITHM)
