"""MCP request identity: verify the per-agent token, then check the scope on every call.

The agent API mints a short-lived JWT per agent (design §8.3): ES256, signed with the agent
API's private key and checked here with the public key only, so this server can't mint one
(#155); audience `relay-support-agents-mcp`, a lifetime of at most 5 minutes, and the claims
`customer_id`, `conversation_id`, `agent`, `scopes` and `jti`. The MCP server verifies it on
every request and derives the customer from it; no tool takes a customer ID (R11). The
conversation comes from the token for the same reason: the model can never choose it
(approvals and tickets, #16). The verified identity is available to tool code through
`current_identity()` for the duration of one request only.

SECURITY-SENSITIVE (AGENTS.md, CODEOWNERS): a change here needs a line-by-line human review.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Any

import jwt

from relay_support_agents.mcp_server.keys import load_public_key

AUDIENCE = "relay-support-agents-mcp"
ALGORITHM = "ES256"  # the only one accepted: never HS256 or `none`
MAX_LIFETIME = timedelta(minutes=5)
CUSTOMER_ID_PREFIX = "C-"
CONVERSATION_ID_PREFIX = "CV-"
REQUIRED_CLAIMS = ("exp", "iat", "aud", "jti", "customer_id", "conversation_id", "agent", "scopes")


class Scope(StrEnum):
    """What a token allows (policies/PERMISSIONS.md)."""

    ORDERS_READ = "orders:read"
    HELP_READ = "help:read"
    ELIGIBILITY_READ = "eligibility:read"
    ACTIONS_WRITE = "actions:write"
    TICKETS_WRITE = "tickets:write"


class AgentName(StrEnum):
    """Which agent holds the token."""

    ROUTER = "router"
    SUPPORT = "support"
    ACTIONS = "actions"
    ESCALATION = "escalation"
    SINGLE = "single"


# The scopes each agent's token carries (policies/PERMISSIONS.md, "Per-agent permissions").
# The single-agent baseline holds every customer scope; it runs only in evals (AGENT_MODE=single).
AGENT_SCOPES: Mapping[AgentName, frozenset[Scope]] = MappingProxyType(
    {
        AgentName.ROUTER: frozenset(),
        AgentName.SUPPORT: frozenset({Scope.ORDERS_READ, Scope.HELP_READ, Scope.ELIGIBILITY_READ}),
        AgentName.ACTIONS: frozenset({Scope.ACTIONS_WRITE, Scope.ELIGIBILITY_READ}),
        AgentName.ESCALATION: frozenset({Scope.TICKETS_WRITE, Scope.ORDERS_READ}),
        AgentName.SINGLE: frozenset(Scope),
    }
)


class AuthError(Exception):
    """The request is refused. `code` is the error code returned to the caller."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class UnauthenticatedError(AuthError):
    """No token, or a token that fails verification."""

    def __init__(self, detail: str) -> None:
        super().__init__("UNAUTHENTICATED", detail)


class ScopeDeniedError(AuthError):
    """The token is valid but lacks the scope the tool needs."""

    def __init__(self, scope: Scope) -> None:
        super().__init__("SCOPE_DENIED", f"missing scope {scope}")


@dataclass(frozen=True)
class Identity:
    """Who is calling: the customer, the conversation, the agent and its scopes, from a
    verified token."""

    customer_id: str
    agent: AgentName
    scopes: frozenset[Scope]
    token_id: str
    conversation_id: str

    def require_scope(self, scope: Scope) -> None:
        """Raise `ScopeDeniedError` unless the token has `scope`."""
        if scope not in self.scopes:
            raise ScopeDeniedError(scope)


class TokenVerifier:
    """Verifies per-agent tokens with the agent API's public key (`MCP_TOKEN_PUBLIC_KEY`)."""

    def __init__(self, public_key: str) -> None:
        self._key = load_public_key(public_key)

    def verify(self, token: str, now: datetime) -> Identity:
        """The identity in `token`, or `UnauthenticatedError`. Never trusts unverified claims."""
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                # Times are checked against the caller's `now` in `check_lifetime`, not the clock.
                options={
                    "require": list(REQUIRED_CLAIMS),
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError as error:
            raise UnauthenticatedError(f"invalid token: {type(error).__name__}") from error
        check_lifetime(claims, now)
        return identity_from(claims)


def check_lifetime(claims: dict[str, Any], now: datetime) -> None:
    """Expiry against `now` (no leeway), and a lifetime of at most `MAX_LIFETIME`."""
    issued, expires = claims["iat"], claims["exp"]
    if not isinstance(issued, int) or not isinstance(expires, int):
        raise UnauthenticatedError("iat and exp must be integers")
    if now.timestamp() >= expires:
        raise UnauthenticatedError("token expired")
    if expires - issued > MAX_LIFETIME.total_seconds() or expires <= issued:
        raise UnauthenticatedError("token lifetime is longer than 5 minutes")
    if issued > now.timestamp() + 1:
        raise UnauthenticatedError("token issued in the future")


def identity_from(claims: dict[str, Any]) -> Identity:
    """Validate the custom claims strictly: unknown agents or scopes are refused."""
    customer_id, conversation_id, agent, scopes, token_id = (
        claims["customer_id"],
        claims["conversation_id"],
        claims["agent"],
        claims["scopes"],
        claims["jti"],
    )
    if not isinstance(customer_id, str) or not is_customer_id(customer_id):
        raise UnauthenticatedError("invalid customer_id claim")
    if not isinstance(conversation_id, str) or not is_conversation_id(conversation_id):
        raise UnauthenticatedError("invalid conversation_id claim")
    if not isinstance(scopes, str) or not isinstance(token_id, str) or not token_id:
        raise UnauthenticatedError("invalid scopes or jti claim")
    try:
        return Identity(
            customer_id=customer_id,
            agent=AgentName(agent),
            scopes=frozenset(Scope(scope) for scope in scopes.split()),
            token_id=token_id,
            conversation_id=conversation_id,
        )
    except ValueError as error:
        raise UnauthenticatedError("unknown agent or scope") from error


def is_customer_id(value: str) -> bool:
    """`C-` followed by at least three digits."""
    return _prefixed_digits(value, CUSTOMER_ID_PREFIX, 3)


def is_conversation_id(value: str) -> bool:
    """`CV-` followed by at least one digit."""
    return _prefixed_digits(value, CONVERSATION_ID_PREFIX, 1)


def _prefixed_digits(value: str, prefix: str, min_digits: int) -> bool:
    digits = value.removeprefix(prefix)
    return (
        value.startswith(prefix)
        and len(digits) >= min_digits
        and digits.isascii()
        and digits.isdigit()
    )


def bearer_token(authorization: str | None) -> str:
    """The token from an `Authorization: Bearer ...` header."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise UnauthenticatedError("missing bearer token")
    return token.strip()


_identity: ContextVar[Identity | None] = ContextVar("mcp_identity", default=None)


@contextmanager
def identity_scope(identity: Identity) -> Iterator[None]:
    """Make `identity` the current identity for one request."""
    reset = _identity.set(identity)
    try:
        yield
    finally:
        _identity.reset(reset)


def current_identity() -> Identity:
    """The verified identity of the request being handled."""
    identity = _identity.get()
    if identity is None:
        raise UnauthenticatedError("no verified identity for this request")
    return identity
