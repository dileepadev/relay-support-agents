"""Approval tokens are accepted only for the exact refund, once, within their lifetime."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_support_agents.domain.approvals import (
    ApprovalStatus,
    Binding,
    Decision,
    StoredApproval,
    TokenProblem,
    approve,
    check_token,
    hash_token,
    new_token,
    pending_expired,
    reject,
    token_expired,
)
from relay_support_agents.domain.models import RefundReason
from relay_support_agents.domain.policy import ApprovalLifetimes

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
LIFETIMES = ApprovalLifetimes(token_ttl_hours=24, pending_ttl_hours=24)
BINDING = Binding("C-104", "HP-48213", ("OI-9",), Decimal("120.00"), RefundReason.DAMAGED)


def approval(**changes: Any) -> StoredApproval:
    values: dict[str, Any] = {
        "id": "AP-1",
        "status": ApprovalStatus.APPROVED,
        "payload": BINDING.as_payload(),
        "created_at": NOW - timedelta(hours=2),
        "decided_at": NOW - timedelta(hours=1),
    }
    return StoredApproval(**{**values, **changes})


def test_a_fresh_token_for_the_exact_refund_is_accepted() -> None:
    assert check_token(approval(), BINDING, NOW, LIFETIMES) is None


@pytest.mark.parametrize(
    ("stored", "problem"),
    [
        (None, TokenProblem.UNKNOWN),
        (approval(status=ApprovalStatus.USED), TokenProblem.NOT_APPROVED),
        (approval(status=ApprovalStatus.PENDING, decided_at=None), TokenProblem.NOT_APPROVED),
        (approval(status=ApprovalStatus.REJECTED), TokenProblem.NOT_APPROVED),
        (approval(decided_at=None), TokenProblem.NOT_APPROVED),
        (approval(payload={**BINDING.as_payload(), "amount": "119.00"}), TokenProblem.MISMATCH),
        (approval(payload={**BINDING.as_payload(), "item_ids": ["OI-8"]}), TokenProblem.MISMATCH),
        (
            approval(payload={**BINDING.as_payload(), "customer_id": "C-105"}),
            TokenProblem.MISMATCH,
        ),
        (approval(decided_at=NOW - timedelta(hours=24, seconds=1)), TokenProblem.EXPIRED),
    ],
    ids=[
        "unknown", "already-used", "still-pending", "rejected", "no-decision-time",
        "other-amount", "other-items", "other-customer", "expired",
    ],
)  # fmt: skip
def test_tokens_are_refused_with_a_reason(
    stored: StoredApproval | None, problem: TokenProblem
) -> None:
    assert check_token(stored, BINDING, NOW, LIFETIMES) is problem


def test_the_binding_ignores_item_order_but_not_amount_precision() -> None:
    swapped = Binding("C-104", "HP-1", ("OI-2", "OI-1"), Decimal("5"), RefundReason.LATE)
    sorted_ = Binding("C-104", "HP-1", ("OI-1", "OI-2"), Decimal("5.00"), RefundReason.LATE)

    assert swapped.as_payload() == sorted_.as_payload()
    assert sorted_.as_payload()["amount"] == "5.00"


def test_lifetimes_end_exactly_at_their_hour() -> None:
    decided = NOW - timedelta(hours=24)

    assert not token_expired(decided, NOW, LIFETIMES)
    assert token_expired(decided, NOW + timedelta(microseconds=1), LIFETIMES)
    assert not pending_expired(decided, NOW, LIFETIMES)
    assert pending_expired(decided, NOW + timedelta(microseconds=1), LIFETIMES)


def test_tokens_are_random_and_only_their_hash_is_kept() -> None:
    first, first_hash = new_token()
    second, _ = new_token()

    assert first != second
    assert len(first) >= 40
    assert first_hash == hash_token(first) != first


def test_a_specialist_must_give_a_reason_to_approve() -> None:
    with pytest.raises(ValueError, match="reason"):
        approve(None, Decision("AP-1", "staff:S-12", "  "), NOW, LIFETIMES)  # type: ignore[arg-type]


def test_a_specialist_must_give_a_reason_to_reject() -> None:
    with pytest.raises(ValueError, match="reason"):
        reject(None, Decision("AP-1", "staff:S-12", ""), NOW)  # type: ignore[arg-type]
