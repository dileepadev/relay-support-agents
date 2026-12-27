"""Token verification refuses anything but a valid, short-lived, correctly scoped token."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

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
from relay_support_agents.mcp_server.keys import generate_key_pair, load_private_key, public_pem

PRIVATE_PEM, PUBLIC_PEM = generate_key_pair()
KEY = load_private_key(PRIVATE_PEM)
OTHER_KEY = load_private_key(generate_key_pair()[0])
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
VERIFIER = TokenVerifier(PUBLIC_PEM)


def claims(**overrides: Any) -> dict[str, Any]:
    issued = int(NOW.timestamp())
    values = {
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
    return {k: v for k, v in values.items() if v is not None}


def token(key: ec.EllipticCurvePrivateKey = KEY, **overrides: Any) -> str:
    return jwt.encode(claims(**overrides), key, algorithm="ES256")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def hs256_with_the_public_key() -> str:
    """The key-confusion forgery: valid claims, signed HS256 with the public key as the secret.
    Built by hand, because PyJWT refuses to sign it."""
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    signing_input = f"{header}.{_b64(json.dumps(claims()).encode())}"
    mac = hmac.new(PUBLIC_PEM.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(mac)}"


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
    dev = DevClaims("C-101", AgentName.ACTIONS, frozenset({Scope.ACTIONS_WRITE}))
    minted = mint_dev_token(KEY, dev, now=NOW)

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
        jwt.encode(claims(), "", algorithm="none"),
        hs256_with_the_public_key(),
        jwt.encode(claims(), "k" * 64, algorithm="HS512"),
        jwt.encode(claims(), ec.generate_private_key(ec.SECP384R1()), algorithm="ES384"),
        "not-a-token",
    ],
    ids=[
        "bad-signature", "wrong-audience", "expired", "issued-long-ago", "lifetime-over-5-min",
        "issued-in-future", "non-integer-iat", "no-jti", "no-customer", "short-customer-id",
        "non-numeric-customer-id", "integer-customer-id", "no-conversation",
        "empty-conversation-number", "customer-id-as-conversation", "integer-conversation",
        "unknown-agent", "unknown-scope",
        "scopes-not-a-string", "empty-jti", "alg-none", "hs256-with-public-key", "alg-hs512",
        "alg-es384", "garbage",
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


def test_the_verifier_takes_only_a_p256_public_key() -> None:
    with pytest.raises(ValueError, match="not a PEM public key"):
        TokenVerifier("short")
    with pytest.raises(ValueError, match="not a PEM public key"):
        TokenVerifier(PRIVATE_PEM)  # the MCP server is never given the private key
    with pytest.raises(ValueError, match="P-256"):
        TokenVerifier(public_pem(ec.generate_private_key(ec.SECP384R1()).public_key()))


def test_a_one_line_env_value_reads_as_the_key() -> None:
    one_line = PUBLIC_PEM.strip().replace("\n", "\\n")

    assert TokenVerifier(one_line).verify(token(), NOW).customer_id == "C-104"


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
