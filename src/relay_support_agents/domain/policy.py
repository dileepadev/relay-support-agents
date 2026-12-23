"""The policy engine: deterministic decisions for every write action (policies/POLICY.md).

Pure functions over domain facts, `now` and the policy config: no I/O, no LLM, no clock.
Each decision has a route (`auto`, `approval`, `escalate`, `deny`), the rule IDs that
decided it, a reason code, the customer-safe reason text for that code, and the policy
version. Tools call it when checking eligibility and again when executing.

SECURITY-SENSITIVE (AGENTS.md, CODEOWNERS): a change here needs a line-by-line human review
and 100% branch coverage. Never move a rule into a prompt.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.domain.models import (
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    RefundReason,
    RefundRecord,
    RefundStatus,
)

POLICIES_DIR = Path(__file__).parents[3] / "policies"
CURRENT_POLICY = POLICIES_DIR / "2026-12-22.yaml"
ZERO = Decimal(0)
# Q1 (POLICY.md): refunds waiting for approval count toward the 24-hour total.
COUNTED_REFUND_STATUSES = frozenset({RefundStatus.COMPLETED, RefundStatus.PENDING_APPROVAL})
# Q2: damage and missing-item claims use R9's window instead of R1's.
CLAIM_REASONS = frozenset({RefundReason.DAMAGED, RefundReason.MISSING})


class Route(StrEnum):
    """What happens next."""

    AUTO = "auto"
    APPROVAL = "approval"
    ESCALATE = "escalate"
    DENY = "deny"


class ReasonCode(StrEnum):
    """Why, as a code. The customer-safe text for each code is in `REASON_TEXT`."""

    ACCOUNT_REVIEW = "account_review"
    NOT_DELIVERED = "not_delivered"
    OUTSIDE_RETURN_WINDOW = "outside_return_window"
    OUTSIDE_CLAIM_WINDOW = "outside_claim_window"
    PHOTO_REQUIRED = "photo_required"
    FINAL_SALE = "final_sale"
    INVALID_AMOUNT = "invalid_amount"
    ABOVE_REFUNDABLE = "above_refundable"
    AUTO_APPROVED = "auto_approved"
    NEEDS_APPROVAL = "needs_approval"
    ABOVE_APPROVAL_LIMIT = "above_approval_limit"
    CANCELLABLE = "cancellable"
    NOT_CANCELLABLE = "not_cancellable"
    ADDRESS_CHANGEABLE = "address_changeable"
    ADDRESS_LOCKED = "address_locked"
    CODE_NOT_VERIFIED = "code_not_verified"
    CREDIT_ALLOWED = "credit_allowed"
    CREDIT_ABOVE_MAX = "credit_above_max"
    CREDIT_TOO_SOON = "credit_too_soon"
    RISK_REVIEW = "risk_review"


# Customer-safe text, returned verbatim. Placeholders are filled only with numbers from the
# policy config, amounts computed here, and order-status enum values: never with free text.
REASON_TEXT: dict[ReasonCode, str] = {
    ReasonCode.ACCOUNT_REVIEW: "This needs a specialist to review. A person will follow up.",
    ReasonCode.NOT_DELIVERED: "This order hasn't been delivered yet.",
    ReasonCode.OUTSIDE_RETURN_WINDOW: "This order is outside the {days}-day return window.",
    ReasonCode.OUTSIDE_CLAIM_WINDOW: (
        "Damaged or missing items must be reported within {days} days of delivery."
    ),
    ReasonCode.PHOTO_REQUIRED: "A photo of the item is needed before this claim can go ahead.",
    ReasonCode.FINAL_SALE: "Final-sale items can't be refunded.",
    ReasonCode.INVALID_AMOUNT: "The refund amount must be more than 0.00.",
    ReasonCode.ABOVE_REFUNDABLE: "The most that can be refunded is {amount}.",
    ReasonCode.AUTO_APPROVED: "Eligible for an immediate refund.",
    ReasonCode.NEEDS_APPROVAL: "A specialist will approve this refund.",
    ReasonCode.ABOVE_APPROVAL_LIMIT: "This amount needs a specialist.",
    ReasonCode.CANCELLABLE: "This order can be cancelled.",
    ReasonCode.NOT_CANCELLABLE: "This order is already {status}, so it can't be cancelled.",
    ReasonCode.ADDRESS_CHANGEABLE: "The shipping address can be updated.",
    ReasonCode.ADDRESS_LOCKED: "This order is already {status}, so its address can't change.",
    ReasonCode.CODE_NOT_VERIFIED: "The one-time code wasn't verified. You can ask for a new code.",
    ReasonCode.CREDIT_ALLOWED: "Eligible for goodwill store credit.",
    ReasonCode.CREDIT_ABOVE_MAX: "Goodwill store credit can be at most {amount}.",
    ReasonCode.CREDIT_TOO_SOON: "Goodwill store credit is available once every {days} days.",
    ReasonCode.RISK_REVIEW: "A specialist will check this before it goes ahead.",
}


class OwnershipError(ValueError):
    """An order or item doesn't belong to the customer (R11). Tools return NOT_FOUND first."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RefundLimits(_Section):
    """R1 and R4-R6."""

    return_window_days: int = Field(gt=0)
    aggregate_window_hours: int = Field(gt=0)
    auto_approve_limit: Decimal = Field(gt=0)
    approval_limit: Decimal = Field(gt=0)


class StatusRule(_Section):
    """R7: the statuses an order may be in for the action."""

    allowed_order_statuses: frozenset[OrderStatus]


class AddressRule(StatusRule):
    """R8."""

    requires_one_time_code: bool


class DamageClaimRule(_Section):
    """R9."""

    report_window_days: int = Field(gt=0)
    requires_photo_evidence: bool


class GoodwillRule(_Section):
    """R10."""

    max_amount: Decimal = Field(gt=0)
    min_days_between_grants: int = Field(gt=0)


class ApprovalLifetimes(_Section):
    """R5: how long a specialist's approval token and a pending approval stay valid (Q5)."""

    token_ttl_hours: int = Field(gt=0)
    pending_ttl_hours: int = Field(gt=0)


class PolicyConfig(_Section):
    """One policy version's limits and windows (`policies/<version>.yaml`)."""

    policy_version: str = Field(min_length=1)
    store: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    refunds: RefundLimits
    cancellation: StatusRule
    address_change: AddressRule
    damage_claims: DamageClaimRule
    goodwill_credit: GoodwillRule
    # None only in versions before 2026-12-22, which had no approval lifetimes; the write
    # tools refuse to start with such a policy.
    approvals: ApprovalLifetimes | None = None


def load_policy(path: Path = CURRENT_POLICY) -> PolicyConfig:
    """Read and validate a policy file."""
    return PolicyConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Decision:
    """A policy decision. `refundable` is set for refund decisions only."""

    route: Route
    rule_ids: tuple[str, ...]
    reason_code: ReasonCode
    reason: str
    policy_version: str
    refundable: Decimal | None = None


def _decide(
    policy: PolicyConfig,
    route: Route,
    rule_ids: tuple[str, ...],
    code: ReasonCode,
    refundable: Decimal | None = None,
    **values: object,
) -> Decision:
    return Decision(
        route=route,
        rule_ids=rule_ids,
        reason_code=code,
        reason=REASON_TEXT[code].format(**values),
        policy_version=policy.policy_version,
        refundable=refundable,
    )


def _check_ownership(customer: Customer, order: Order, items: Sequence[OrderItem] = ()) -> None:
    if order.customer_id != customer.id:
        raise OwnershipError("the order doesn't belong to the customer")
    if any(item.order_id != order.id for item in items):
        raise OwnershipError("an item doesn't belong to the order")


def _account_risk(policy: PolicyConfig, customer: Customer, order: Order | None) -> Decision | None:
    """R6: a fraud-flagged account or an open chargeback on the order escalates (Q3)."""
    if customer.fraud_flag or (order is not None and order.chargeback_open):
        return _decide(policy, Route.ESCALATE, ("R6",), ReasonCode.ACCOUNT_REVIEW)
    return None


def refund_window_total(
    refunds: Iterable[RefundRecord], now: datetime, policy: PolicyConfig
) -> Decimal:
    """The customer's refunds in the R4 window before `now`, pending ones included (Q1)."""
    start = now - timedelta(hours=policy.refunds.aggregate_window_hours)
    return sum(
        (
            refund.amount
            for refund in refunds
            if refund.status in COUNTED_REFUND_STATUSES and start <= refund.created_at <= now
        ),
        ZERO,
    )


@dataclass(frozen=True)
class RefundRequest:
    """A refund to decide. `amount` None means the full refundable amount of the items."""

    customer: Customer
    order: Order
    items: tuple[OrderItem, ...]
    reason: RefundReason
    amount: Decimal | None = None
    risk_flagged: bool = False


def decide_refund(
    request: RefundRequest, window_total: Decimal, now: datetime, policy: PolicyConfig
) -> Decision:
    """Decide a refund in POLICY.md's order: R6, R1 or R9, R2, R3, then R4-R6 by amount.

    `window_total` is `refund_window_total` of the customer's other refunds; this refund
    is added to it here. A risk-flagged conversation never auto-approves: a refund R4 would
    approve goes to a specialist under R5 instead (design §8.5).
    """
    if not request.items:
        raise ValueError("a refund needs at least one item")
    _check_ownership(request.customer, request.order, request.items)
    risk = _account_risk(policy, request.customer, request.order)
    if risk is not None:
        return risk
    timing = _check_timing(request, now, policy)
    if timing is not None:
        return timing
    claim_rules = ("R9",) if request.reason in CLAIM_REASONS else ()
    if any(item.final_sale for item in request.items):
        return _decide(policy, Route.DENY, ("R2",), ReasonCode.FINAL_SALE, ZERO)
    refundable = sum((item.refundable for item in request.items), ZERO)
    if request.amount is not None and request.amount <= 0:
        return _decide(policy, Route.DENY, ("R3",), ReasonCode.INVALID_AMOUNT, refundable)
    amount = refundable if request.amount is None else request.amount
    if refundable <= 0 or amount > refundable:
        return _decide(
            policy, Route.DENY, ("R3",), ReasonCode.ABOVE_REFUNDABLE, refundable, amount=refundable
        )
    total = window_total + amount
    return _route_by_amount(policy, total, claim_rules, refundable, request.risk_flagged)


def _check_timing(request: RefundRequest, now: datetime, policy: PolicyConfig) -> Decision | None:
    """R1 for ordinary refunds; R9 (window and photo) for damage and missing claims (Q2)."""
    delivered_at = request.order.delivered_at
    is_claim = request.reason in CLAIM_REASONS
    rule = "R9" if is_claim else "R1"
    if delivered_at is None:
        return _decide(policy, Route.DENY, (rule,), ReasonCode.NOT_DELIVERED, ZERO)
    if is_claim:
        claims = policy.damage_claims
        if now - delivered_at > timedelta(days=claims.report_window_days):
            return _decide(
                policy,
                Route.DENY,
                ("R9",),
                ReasonCode.OUTSIDE_CLAIM_WINDOW,
                ZERO,
                days=claims.report_window_days,
            )
        # Q6: photo evidence is a fixture flag on each item, never read from the chat.
        if claims.requires_photo_evidence and not all(
            item.damage_photo_on_file for item in request.items
        ):
            return _decide(policy, Route.DENY, ("R9",), ReasonCode.PHOTO_REQUIRED, ZERO)
        return None
    window = policy.refunds.return_window_days
    if now - delivered_at > timedelta(days=window):
        return _decide(
            policy, Route.DENY, ("R1",), ReasonCode.OUTSIDE_RETURN_WINDOW, ZERO, days=window
        )
    return None


def _route_by_amount(
    policy: PolicyConfig,
    total: Decimal,
    claim_rules: tuple[str, ...],
    refundable: Decimal,
    risk_flagged: bool,
) -> Decision:
    """R4 auto, R5 approval, R6 escalate, by the 24-hour total including this refund."""
    limits = policy.refunds
    if total <= limits.auto_approve_limit and risk_flagged:
        return _decide(
            policy, Route.APPROVAL, (*claim_rules, "R5"), ReasonCode.RISK_REVIEW, refundable
        )
    if total <= limits.auto_approve_limit:
        return _decide(
            policy, Route.AUTO, (*claim_rules, "R4"), ReasonCode.AUTO_APPROVED, refundable
        )
    if total <= limits.approval_limit:
        return _decide(
            policy, Route.APPROVAL, (*claim_rules, "R5"), ReasonCode.NEEDS_APPROVAL, refundable
        )
    return _decide(
        policy, Route.ESCALATE, (*claim_rules, "R6"), ReasonCode.ABOVE_APPROVAL_LIMIT, refundable
    )


def decide_cancellation(customer: Customer, order: Order, policy: PolicyConfig) -> Decision:
    """R6 first (Q3), then R7: cancel only before shipment."""
    _check_ownership(customer, order)
    risk = _account_risk(policy, customer, order)
    if risk is not None:
        return risk
    if order.status not in policy.cancellation.allowed_order_statuses:
        return _decide(
            policy, Route.DENY, ("R7",), ReasonCode.NOT_CANCELLABLE, status=order.status.value
        )
    return _decide(policy, Route.AUTO, ("R7",), ReasonCode.CANCELLABLE)


def decide_address_change(
    customer: Customer, order: Order, *, code_verified: bool, policy: PolicyConfig
) -> Decision:
    """R6 first (Q3), then R8: before fulfillment, and only after the one-time code."""
    _check_ownership(customer, order)
    risk = _account_risk(policy, customer, order)
    if risk is not None:
        return risk
    rule = policy.address_change
    if order.status not in rule.allowed_order_statuses:
        return _decide(
            policy, Route.DENY, ("R8",), ReasonCode.ADDRESS_LOCKED, status=order.status.value
        )
    if rule.requires_one_time_code and not code_verified:
        return _decide(policy, Route.DENY, ("R8",), ReasonCode.CODE_NOT_VERIFIED)
    return _decide(policy, Route.AUTO, ("R8",), ReasonCode.ADDRESS_CHANGEABLE)


@dataclass(frozen=True)
class CreditRequest:
    """Goodwill credit to decide; `order` is the order it relates to, if any."""

    customer: Customer
    amount: Decimal
    last_grant_at: datetime | None
    order: Order | None = None
    risk_flagged: bool = False


def decide_goodwill_credit(request: CreditRequest, now: datetime, policy: PolicyConfig) -> Decision:
    """R6 first (Q3), then R10: at most the maximum, at most once per period.

    Credit is not part of the R4 refund total (Q4). Credit has no approval step, so in a
    risk-flagged conversation it goes to a human under R6 instead (design §8.5).
    """
    if request.order is not None:
        _check_ownership(request.customer, request.order)
    risk = _account_risk(policy, request.customer, request.order)
    if risk is not None:
        return risk
    if request.amount <= 0:
        raise ValueError("a credit amount must be positive")
    rule = policy.goodwill_credit
    if request.amount > rule.max_amount:
        return _decide(
            policy, Route.DENY, ("R10",), ReasonCode.CREDIT_ABOVE_MAX, amount=rule.max_amount
        )
    period = timedelta(days=rule.min_days_between_grants)
    if request.last_grant_at is not None and now - request.last_grant_at < period:
        return _decide(
            policy,
            Route.DENY,
            ("R10",),
            ReasonCode.CREDIT_TOO_SOON,
            days=rule.min_days_between_grants,
        )
    if request.risk_flagged:
        return _decide(policy, Route.ESCALATE, ("R6",), ReasonCode.RISK_REVIEW)
    return _decide(policy, Route.AUTO, ("R10",), ReasonCode.CREDIT_ALLOWED)
