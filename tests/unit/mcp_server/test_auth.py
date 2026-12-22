"""Token verification refuses anything but a valid, short-lived, correctly scoped token."""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from pydantic import SecretStr

from relay_support_agents.mcp_server.auth import (
    AUDIENCE,
    AgentName,
    Identity,
    Scope,
    ScopeDeniedError,
    TokenVerifier,
    UnauthenticatedError,
    bearer_token,
    current_identity,
    identity_scope,
)
from relay_support_agents.mcp_server.dev_tokens import DevClaims, mint_dev_token

KEY = SecretStr("test-signing-key-" + "x" * 32)
OTHER_KEY = SecretStr("another-signing-key-" + "y" * 32)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
VERIFIER = TokenVerifier(KEY)


def token(key: SecretStr = KEY, **overrides: Any) -> str:
    issued = int(NOW.timestamp())
    claims = {
        "aud": AUDIENCE,
        "iat": issued,
        "exp": issued + 300,
        "jti": "token-1",
        "customer_id": "C-104",
        "conversation_id": "CV-7",
        "agent": "support",
        "scopes": "orders:read help:read",
        **overrides,
    }
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key.get_secret_value(), algorithm="HS256")


def test_a_valid_token_gives_the_identity() -> None:
    identity = VERIFIER.verify(token(), NOW)

    assert identity == Identity(
        customer_id="C-104",
        agent=AgentName.SUPPORT,
        scopes=frozenset({Scope.ORDERS_READ, Scope.HELP_READ}),
        token_id="token-1",
        conversation_id="CV-7",
    )


def test_the_dev_minter_makes_tokens_the_verifier_accepts() -> None:
    claims = DevClaims("C-101", AgentName.ACTIONS, frozenset({Scope.ACTIONS_WRITE}))
    minted = mint_dev_token(KEY, claims, now=NOW)

    assert VERIFIER.verify(minted, NOW).scopes == {Scope.ACTIONS_WRITE}


@pytest.mark.parametrize(
    "bad",
    [
        token(OTHER_KEY),
        token(aud="another-service"),
        token(exp=int(NOW.timestamp())),
        token(iat=int(NOW.timestamp()) - 400, exp=int(NOW.timestamp()) + 10),
        token(exp=int(NOW.timestamp()) + 301),
        token(iat=int(NOW.timestamp()) + 60, exp=int(NOW.timestamp()) + 120),
        token(iat="yesterday"),
        token(jti=None),
        token(customer_id=None),
        token(customer_id="C-1"),
        token(customer_id="C-10x"),
        token(customer_id=104),
        token(conversation_id=None),
        token(conversation_id="CV-"),
        token(conversation_id="C-104"),
        token(conversation_id=7),
        token(agent="admin"),
        token(scopes="orders:read admin:all"),
        token(scopes=["orders:read"]),
        token(jti=""),
        jwt.encode({"aud": AUDIENCE}, "", algorithm="none"),
        jwt.encode({"aud": AUDIENCE}, KEY.get_secret_value() * 2, algorithm="HS512"),
        "not-a-token",
    ],
    ids=[
        "bad-signature", "wrong-audience", "expired", "issued-long-ago", "lifetime-over-5-min",
        "issued-in-future", "non-integer-iat", "no-jti", "no-customer", "short-customer-id",
        "non-numeric-customer-id", "integer-customer-id", "no-conversation",
        "empty-conversation-number", "customer-id-as-conversation", "integer-conversation",
        "unknown-agent", "unknown-scope",
        "scopes-not-a-string", "empty-jti", "alg-none", "alg-hs512", "garbage",
    ],
)  # fmt: skip
def test_bad_tokens_are_refused(bad: str) -> None:
    with pytest.raises(UnauthenticatedError) as raised:
        VERIFIER.verify(bad, NOW)

    assert raised.value.code == "UNAUTHENTICATED"


def test_a_token_is_valid_until_its_last_second() -> None:
    assert VERIFIER.verify(token(), NOW + timedelta(seconds=299)).customer_id == "C-104"
    with pytest.raises(UnauthenticatedError):
        VERIFIER.verify(token(), NOW + timedelta(seconds=300))


def test_short_signing_keys_are_refused() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        TokenVerifier(SecretStr("short"))


def test_require_scope() -> None:
    identity = VERIFIER.verify(token(), NOW)

    identity.require_scope(Scope.ORDERS_READ)
    with pytest.raises(ScopeDeniedError) as raised:
        identity.require_scope(Scope.ACTIONS_WRITE)
    assert raised.value.code == "SCOPE_DENIED"


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ", "Bearer"])
def test_missing_or_malformed_bearer_headers(header: str | None) -> None:
    with pytest.raises(UnauthenticatedError):
        bearer_token(header)


def test_bearer_tokens_are_read_case_insensitively() -> None:
    assert bearer_token("bearer abc.def ") == "abc.def"


def test_the_identity_exists_only_inside_its_request() -> None:
    identity = VERIFIER.verify(token(), NOW)

    with identity_scope(identity):
        assert current_identity() is identity
    with pytest.raises(UnauthenticatedError):
        current_identity()
