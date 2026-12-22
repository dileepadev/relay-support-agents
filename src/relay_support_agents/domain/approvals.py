"""Single-use approval tokens bound to exact refund parameters (R5, ADR 005).

When `request_refund` needs a specialist, the MCP server records a pending approval with the
refund's binding (customer, order, items, amount, reason). When the specialist approves, the
API calls `approve`, which returns a random token once and stores only its SHA-256 hash. The
Actions agent passes the token back to `request_refund`; the MCP server accepts it only if

- its hash matches an approval in status `approved`,
- the approval's binding equals the refund being executed,
- it is within `token_ttl_hours` of the decision,

and then marks the approval `used` in the same transaction as the refund. An altered token has
no matching hash; a reused one finds the approval already `used`.

SECURITY-SENSITIVE: a change here needs a line-by-line human review (same as domain/policy.py).
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

import psycopg

from relay_support_agents.domain.models import RefundReason
from relay_support_agents.domain.policy import ApprovalLifetimes

TOKEN_BYTES = 32


class ApprovalStatus(StrEnum):
    """An approval's state (the `approvals.status` check constraint)."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    USED = "used"


class TokenProblem(StrEnum):
    """Why an approval token was refused. Codes only: never echoes the token."""

    UNKNOWN = "approval_unknown"
    NOT_APPROVED = "approval_not_approved"
    MISMATCH = "approval_mismatch"
    EXPIRED = "approval_expired"


@dataclass(frozen=True)
class Binding:
    """The exact refund an approval allows."""

    customer_id: str
    order_id: str
    item_ids: tuple[str, ...]
    amount: Decimal
    reason: RefundReason

    def as_payload(self) -> dict[str, Any]:
        """The `approvals.payload` JSON: items sorted, the amount as a 2-place string."""
        return {
            "customer_id": self.customer_id,
            "order_id": self.order_id,
            "item_ids": sorted(self.item_ids),
            "amount": f"{self.amount:.2f}",
            "reason": self.reason.value,
        }


def hash_token(token: str) -> str:
    """SHA-256 of the token; the only form ever stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str]:
    """A fresh random token and its hash."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    return token, hash_token(token)


def token_expired(decided_at: datetime, now: datetime, lifetimes: ApprovalLifetimes) -> bool:
    """True once `token_ttl_hours` have passed since the decision."""
    return now > decided_at + timedelta(hours=lifetimes.token_ttl_hours)


def pending_expired(created_at: datetime, now: datetime, lifetimes: ApprovalLifetimes) -> bool:
    """True once `pending_ttl_hours` have passed since the approval was requested."""
    return now > created_at + timedelta(hours=lifetimes.pending_ttl_hours)


@dataclass(frozen=True)
class StoredApproval:
    """An approval row as the token check needs it."""

    id: str
    status: ApprovalStatus
    payload: dict[str, Any]
    created_at: datetime
    decided_at: datetime | None


def check_token(
    approval: StoredApproval | None,
    binding: Binding,
    now: datetime,
    lifetimes: ApprovalLifetimes,
) -> TokenProblem | None:
    """None if the approval found by the token's hash allows exactly `binding` right now."""
    if approval is None:
        return TokenProblem.UNKNOWN
    if approval.status is not ApprovalStatus.APPROVED or approval.decided_at is None:
        return TokenProblem.NOT_APPROVED
    if approval.payload != binding.as_payload():
        return TokenProblem.MISMATCH
    if token_expired(approval.decided_at, now, lifetimes):
        return TokenProblem.EXPIRED
    return None


APPROVE = """
UPDATE approvals
SET status = 'approved', decided_by = %(by)s, reason = %(reason)s, decided_at = %(now)s,
    token_hash = %(hash)s
WHERE id = %(id)s AND status = 'pending' AND created_at >= %(oldest)s
"""
REJECT = """
UPDATE approvals SET status = 'rejected', decided_by = %(by)s, reason = %(reason)s,
    decided_at = %(now)s
WHERE id = %(id)s AND status = 'pending'
"""


@dataclass(frozen=True)
class Decision:
    """A specialist's decision: who, and the reason they must give."""

    approval_id: str
    decided_by: str
    reason: str


def approve(
    conn: psycopg.Connection, decision: Decision, now: datetime, lifetimes: ApprovalLifetimes
) -> str | None:
    """Approve a pending, unexpired approval; the token, returned once, or None."""
    if not decision.reason.strip():
        raise ValueError("a specialist must give a reason")
    token, token_hash = new_token()
    oldest = now - timedelta(hours=lifetimes.pending_ttl_hours)
    params = {"id": decision.approval_id, "by": decision.decided_by, "reason": decision.reason}
    cursor = conn.execute(APPROVE, {**params, "now": now, "hash": token_hash, "oldest": oldest})
    return token if cursor.rowcount == 1 else None


def reject(conn: psycopg.Connection, decision: Decision, now: datetime) -> bool:
    """Reject a pending approval; True if it was pending."""
    if not decision.reason.strip():
        raise ValueError("a specialist must give a reason")
    params = {"id": decision.approval_id, "by": decision.decided_by, "reason": decision.reason}
    return conn.execute(REJECT, {**params, "now": now}).rowcount == 1
