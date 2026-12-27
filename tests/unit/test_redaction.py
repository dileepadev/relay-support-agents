"""Redaction masks personal data and secrets, and leaves the app's references readable (#44)."""

import base64
import hashlib
import secrets

import pytest

from relay_support_agents.observability.redaction import (
    REDACTED,
    redact_attributes,
    redact_text,
    redact_value,
)

APPROVAL_TOKEN = secrets.token_urlsafe(32)  # the shape `domain/approvals.py` issues


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# A JWT-shaped string, built here so no token literal sits in the repository (gitleaks).
JWT = ".".join(_b64(part) for part in ('{"alg":"HS256"}', '{"sub":"C-101"}', "signature-value"))


@pytest.mark.parametrize(
    ("secret", "context", "marker"),
    [
        ("dana.reyes@example.com", "write to {} please", "[EMAIL]"),
        ("(555) 010-4477", "call me on {}", "[PHONE]"),
        ("4111 1111 1111 1111", "card {}", "[CARD]"),
        ("482913", "my code is {}", "[CODE]"),
        (APPROVAL_TOKEN, "token {}", "[SECRET]"),
        (JWT, "session {}", "[SECRET]"),
        ("Bearer abc.def", "Authorization: {}", "[SECRET]"),
        ("sk-lf-1234567890abcdef", "key {}", "[SECRET]"),
    ],
)
def test_personal_data_and_secrets_are_masked(secret: str, context: str, marker: str) -> None:
    redacted = redact_text(context.format(secret))
    assert redacted == context.format(marker)
    assert secret not in redacted


@pytest.mark.parametrize(
    "text",
    ["HP-10101", "RF-100001", "AP-100001", "TK-100001", "C-101", "OI-1", "24.00",
     "qwen3:4b-instruct", "claude-sonnet-5-5", "risk-flagged", "CV-1", "CV-504932331187",
     "/v1/conversations/CV-504932331187/messages", "CV-1234567890123456"],
)  # fmt: skip
def test_references_amounts_and_model_names_stay_readable(text: str) -> None:
    assert redact_text(text) == text


def test_secret_keys_are_dropped_whole_at_any_depth() -> None:
    value = {
        "order_id": "HP-10101",
        "approval_token": "not-a-pattern-but-a-secret",
        "nested": [{"password": "hunter2", "note": "mail a@b.co"}],
        "headers": {"Authorization": "Basic abc"},
    }
    assert redact_value(value) == {
        "order_id": "HP-10101",
        "approval_token": REDACTED,
        "nested": [{"password": REDACTED, "note": "mail [EMAIL]"}],
        "headers": {"Authorization": REDACTED},
    }


def test_attribute_keys_are_judged_by_their_last_segment() -> None:
    attributes = {"relay.approval_token": "x", "gen_ai.usage.input_tokens": 12, "relay.code": "OK"}
    assert redact_attributes(attributes) == {
        "relay.approval_token": REDACTED,
        "gen_ai.usage.input_tokens": 12,
        "relay.code": "OK",
    }


def test_the_audit_chains_positions_are_logged_exactly() -> None:
    position = "1234:" + hashlib.sha256(b"row").hexdigest()

    kept = redact_attributes({"audit_head": position, "audit_anchor": position})

    assert kept == {"audit_head": position, "audit_anchor": position}
    assert redact_value(position) == "1234:[SECRET]"  # anywhere else a hash reads as a token


@pytest.mark.parametrize("value", [APPROVAL_TOKEN, f"1:{APPROVAL_TOKEN}", "dana.reyes@example.com"])
def test_only_a_chain_position_survives_under_its_key(value: str) -> None:
    assert redact_attributes({"audit_head": value})["audit_head"] != value
