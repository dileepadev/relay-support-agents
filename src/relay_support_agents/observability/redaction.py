"""Redaction for traces and logs (design §8.9, §13, §15).

Two rules, applied to everything this app exports:

- A secret is never recorded: a value under a secret-looking key (an approval token, a
  password, an authorization header) is replaced whole, and secret-looking text (JWTs,
  API keys, bearer tokens, long opaque tokens, one-time codes) is masked wherever it appears.
- Personal data is masked: email addresses, phone numbers and card numbers.

One exception: the audit chain's positions (`audit_head`, `audit_anchor`, #154) are kept
exactly, or a hash would read as an opaque token. They are public SHA-256 digests, and only a
value in their exact `[row_id]:[64 hex digits]` form is kept.

Traces carry no customer or agent free text in the first place (lengths and kinds only);
this is the net under that rule, and the test that exports a whole conversation holds both.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

REDACTED = "[REDACTED]"
SECRET_KEYS = frozenset(
    {"approval_token", "token", "access_token", "authorization", "password", "secret",
     "api_key", "one_time_code", "otp", "cookie"}
)  # fmt: skip
SECRET_SUFFIXES = ("_token", "_secret", "_password", "_api_key")
CHAIN_POSITION_KEYS = frozenset({"audit_head", "audit_anchor"})
CHAIN_POSITION = re.compile(r"[1-9][0-9]*:[0-9a-f]{64}")  # `domain.audit.HEAD_FORMAT`

# Most specific first: a JWT holds dots and dashes a looser pattern would split.
TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SECRET", re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+")),  # JWT (sessions, MCP tokens)
    ("SECRET", re.compile(r"\bBearer\s+\S+", re.IGNORECASE)),
    ("SECRET", re.compile(r"\b(?:sk|pk)-[\w-]{8,}")),  # provider and Langfuse keys
    ("SECRET", re.compile(r"(?<![\w-])[A-Za-z0-9_-]{40,}(?![\w-])")),  # approval tokens
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    # Digits right after a letter or a hyphen belong to a reference (CV-504932331187), not a number.
    ("CARD", re.compile(r"(?<![\w-])(?:\d[ -]?){13,19}\b")),
    ("PHONE", re.compile(r"(?<![\w-])(?:\+?\d{1,2}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b")),
    # a lone 6-digit number is a one-time code; RF-100001 and HP-10101 are references
    ("CODE", re.compile(r"(?<![\w-])\d{6}(?![\w-])")),
)


def redact_text(text: str) -> str:
    """The text with secrets and personal data replaced by `[KIND]` markers."""
    for kind, pattern in TEXT_PATTERNS:
        text = pattern.sub(f"[{kind}]", text)
    return text


def is_secret_key(key: str) -> bool:
    name = key.lower().rsplit(".", 1)[-1]
    return name in SECRET_KEYS or name.endswith(SECRET_SUFFIXES)


def is_chain_position(key: str, value: str) -> bool:
    """An audit chain position under its own key: a public hash, kept exactly (#154)."""
    return key in CHAIN_POSITION_KEYS and CHAIN_POSITION.fullmatch(value) is not None


def redact_value(value: Any, key: str = "") -> Any:
    """A JSON-like value with secret keys dropped and every string redacted."""
    if key and is_secret_key(key):
        return REDACTED
    if isinstance(value, str):
        return value if is_chain_position(key, value) else redact_text(value)
    if isinstance(value, Mapping):
        return {str(k): redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, tuple):  # OpenTelemetry keeps attribute sequences as tuples
        return tuple(redact_value(item) for item in value)
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return [redact_value(item) for item in value]
    return value


def redact_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Span or log attributes, redacted key by key."""
    return {key: redact_value(value, key) for key, value in attributes.items()}
