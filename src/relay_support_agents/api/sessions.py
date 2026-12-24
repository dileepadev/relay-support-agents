"""Customer and staff sessions for the agent API (design §10).

A customer session is bound to one demo persona and one conversation; a staff session to
one username. Both are short-lived HS256 tokens signed with `API_SESSION_KEY`, a different
key from the MCP tokens, so a session token can never call a tool. Staff passwords are
checked against scrypt hashes from the settings.
"""

import base64
import hashlib
import hmac
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import jwt
from pydantic import SecretStr

ALGORITHM = "HS256"
AUDIENCE = "relay-support-agents-api"
SCRYPT = {"n": 2**14, "r": 8, "p": 1}


class Kind(StrEnum):
    CUSTOMER = "customer"
    STAFF = "staff"


@dataclass(frozen=True)
class Principal:
    """Who is calling: a customer in one conversation, or a staff member."""

    kind: Kind
    subject: str  # the customer ID or the staff username
    conversation_id: str | None = None
    lead: bool = False


class SessionError(Exception):
    """A missing, expired or invalid session token."""


class SessionTokens:
    def __init__(self, key: SecretStr, minutes: int) -> None:
        self._key = key.get_secret_value()
        self._lifetime = timedelta(minutes=minutes)

    def mint(self, principal: Principal, now: datetime) -> str:
        claims = {
            "aud": AUDIENCE,
            "kind": principal.kind.value,
            "sub": principal.subject,
            "cid": principal.conversation_id,
            "lead": principal.lead,
            "iat": int(now.timestamp()),
            "exp": int((now + self._lifetime).timestamp()),
        }
        return jwt.encode(claims, self._key, algorithm=ALGORITHM)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(token, self._key, algorithms=[ALGORITHM], audience=AUDIENCE)
            return Principal(
                Kind(claims["kind"]), str(claims["sub"]), claims.get("cid"), bool(claims["lead"])
            )
        except (jwt.PyJWTError, KeyError, ValueError) as error:
            raise SessionError("invalid session") from error


def hash_password(password: str, salt: bytes | None = None) -> str:
    """`scrypt$<salt>$<hash>`, both base64."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def check_password(stored: str | None, password: str) -> bool:
    """True if `password` matches; an unknown user still costs one hash (no timing hint)."""
    if stored is None or stored.count("$") != 2:
        hash_password(password)
        return False
    _, salt, expected = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **SCRYPT)
    return hmac.compare_digest(base64.b64encode(digest).decode(), expected)


def main() -> None:
    """Print a hash for STAFF_ACCOUNTS from a password read on stdin."""
    sys.stdout.write(hash_password(sys.stdin.readline().rstrip("\n")) + "\n")


if __name__ == "__main__":
    main()
