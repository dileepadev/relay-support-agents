"""Every boundary in policies/POLICY.md, rule by rule."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from relay_support_agents.domain.models import (
    Customer,
    Order,
    OrderStatus,
    RefundReason,
    RefundStatus,
)
from relay_support_agents.domain.policy import (
    REASON_TEXT,
    CreditRequest,
    OwnershipError,
    ReasonCode,
    RefundRequest,
    Route,
    decide_address_change,
    decide_cancellation,
    decide_goodwill_credit,
    decide_refund,
    load_policy,
    refund_window_total,
)
from tests.unit.domain.policy_builders import (
    CUSTOMER,
    NOW,
    POLICY,
    item,
    order,
    past_refund,
    refund,
)

FRAUD = Customer(id="C-101", fraud_flag=True)
ZERO = Decimal(0)


def decide(request: RefundRequest, total: str = "0") -> tuple[Route, tuple[str, ...], ReasonCode]:
    decision = decide_refund(request, Decimal(total), NOW, POLICY)
    assert decision.policy_version == POLICY.policy_version
    return decision.route, decision.rule_ids, decision.reason_code


# --- R6 account risk, first --------------------------------------------------------------


def test_a_fraud_flag_escalates_before_any_other_rule() -> None:
    request = refund(customer=FRAUD, the_order=order(delivered_days_ago=None))

    assert decide(request) == (Route.ESCALATE, ("R6",), ReasonCode.ACCOUNT_REVIEW)


def test_an_open_chargeback_escalates() -> None:
    assert decide(refund(the_order=order(chargeback_open=True)))[0] is Route.ESCALATE


# --- R1 return window --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "route"),
    [(29, Route.AUTO), (30, Route.AUTO), (30 + 1 / 86_400, Route.DENY), (31, Route.DENY)],
    ids=["29-days", "exactly-30-days", "30-days-and-a-second", "31-days"],
)
def test_return_window_boundary(days: float, route: Route) -> None:
    assert decide(refund(the_order=order(delivered_days_ago=days)))[0] is route


def test_outside_the_window_says_so() -> None:
    decision = decide_refund(refund(the_order=order(delivered_days_ago=31)), ZERO, NOW, POLICY)

    assert decision.rule_ids == ("R1",)
    assert decision.reason == "This order is outside the 30-day return window."


def test_an_undelivered_order_is_denied_under_r1() -> None:
    request = refund(the_order=order(status=OrderStatus.SHIPPED, delivered_days_ago=None))

    assert decide(request) == (Route.DENY, ("R1",), ReasonCode.NOT_DELIVERED)


# --- R2 final sale -----------------------------------------------------------------------


def test_any_final_sale_item_in_the_request_denies() -> None:
    items = (item(), item("19.99", final_sale=True, item_id="OI-2"))

    assert decide(refund(items=items)) == (Route.DENY, ("R2",), ReasonCode.FINAL_SALE)


def test_the_regular_item_alone_is_decided_by_amount() -> None:
    assert decide(refund(items=(item("32.00"),)))[0] is Route.AUTO


# --- R3 amount ---------------------------------------------------------------------------


def test_refundable_is_paid_minus_refunded() -> None:
    request = refund("50.00", items=(item("80.00", "30.00"),))

    decision = decide_refund(request, ZERO, NOW, POLICY)

    assert decision.refundable == Decimal("50.00")
    assert decision.route is Route.AUTO


def test_above_refundable_is_denied_with_the_maximum() -> None:
    decision = decide_refund(refund("60.00", items=(item("80.00", "30.00"),)), ZERO, NOW, POLICY)

    assert (decision.route, decision.rule_ids) == (Route.DENY, ("R3",))
    assert decision.reason == "The most that can be refunded is 50.00."


@pytest.mark.parametrize("amount", ["0", "-1.00"])
def test_zero_or_negative_amounts_are_denied(amount: str) -> None:
    assert decide(refund(amount)) == (Route.DENY, ("R3",), ReasonCode.INVALID_AMOUNT)


def test_no_amount_means_the_full_refundable_amount() -> None:
    decision = decide_refund(refund(items=(item("80.00", "30.00"),)), ZERO, NOW, POLICY)

    assert (decision.route, decision.refundable) == (Route.AUTO, Decimal("50.00"))


def test_a_fully_refunded_item_has_nothing_left() -> None:
    request = refund(items=(item("45.00", "45.00"),))

    assert decide(request) == (Route.DENY, ("R3",), ReasonCode.ABOVE_REFUNDABLE)


# --- R4 / R5 / R6 by the 24-hour total ---------------------------------------------------


@pytest.mark.parametrize(
    ("window_total", "amount", "expected"),
    [
        ("0", "24.00", (Route.AUTO, ("R4",))),
        ("45.00", "5.00", (Route.AUTO, ("R4",))),
        ("0", "50.00", (Route.AUTO, ("R4",))),
        ("0", "50.01", (Route.APPROVAL, ("R5",))),
        ("45.00", "10.00", (Route.APPROVAL, ("R5",))),
        ("380.00", "120.00", (Route.APPROVAL, ("R5",))),
        ("380.01", "120.00", (Route.ESCALATE, ("R6",))),
    ],
    ids=["24", "45+5", "50.00", "50.01", "45+10", "500.00", "500.01"],
)
def test_route_by_the_24_hour_total(
    window_total: str, amount: str, expected: tuple[Route, tuple[str, ...]]
) -> None:
    request = refund(amount, items=(item("900.00"),))

    assert decide(request, window_total)[:2] == expected


def test_the_window_counts_completed_and_pending_refunds_in_the_last_24_hours() -> None:
    refunds = [
        past_refund("45.00", hours_ago=3),
        past_refund("10.00", hours_ago=23.9, status=RefundStatus.PENDING_APPROVAL),
        past_refund("99.00", hours_ago=1, status=RefundStatus.REJECTED),
        past_refund("20.00", hours_ago=24),
        past_refund("30.00", hours_ago=24.01),
        past_refund("70.00", hours_ago=-1),
    ]

    assert refund_window_total(refunds, NOW, POLICY) == Decimal("75.00")


# --- R9 damaged or missing items ---------------------------------------------------------


def test_the_damaged_lamp_needs_approval_under_r9_and_r5() -> None:
    request = refund(items=(item("120.00", photo=True),), reason=RefundReason.DAMAGED)

    assert decide(request)[:2] == (Route.APPROVAL, ("R9", "R5"))


@pytest.mark.parametrize(
    ("days", "route"),
    [(14, Route.AUTO), (14 + 1 / 86_400, Route.DENY), (20, Route.DENY)],
    ids=["exactly-14-days", "14-days-and-a-second", "20-days"],
)
def test_claim_window_boundary(days: float, route: Route) -> None:
    request = refund(
        items=(item(photo=True),),
        reason=RefundReason.MISSING,
        the_order=order(delivered_days_ago=days),
    )

    assert decide(request)[0] is route


def test_a_claim_outside_its_window_says_so() -> None:
    request = refund(
        items=(item(photo=True),),
        reason=RefundReason.DAMAGED,
        the_order=order(delivered_days_ago=20),
    )

    decision = decide_refund(request, ZERO, NOW, POLICY)

    assert decision.rule_ids == ("R9",)
    assert (
        decision.reason == "Damaged or missing items must be reported within 14 days of delivery."
    )


def test_a_claim_without_a_photo_is_denied() -> None:
    request = refund(items=(item(),), reason=RefundReason.DAMAGED)

    assert decide(request) == (Route.DENY, ("R9",), ReasonCode.PHOTO_REQUIRED)


def test_an_undelivered_claim_is_denied_under_r9() -> None:
    request = refund(
        items=(item(photo=True),),
        reason=RefundReason.MISSING,
        the_order=order(status=OrderStatus.SHIPPED, delivered_days_ago=None),
    )

    assert decide(request) == (Route.DENY, ("R9",), ReasonCode.NOT_DELIVERED)


def test_claims_skip_the_return_window_but_not_final_sale() -> None:
    photo_final_sale = item(photo=True, final_sale=True)
    request = refund(items=(photo_final_sale,), reason=RefundReason.DAMAGED)

    assert decide(request)[:2] == (Route.DENY, ("R2",))


def test_photo_evidence_can_be_switched_off_in_the_policy() -> None:
    claims = POLICY.damage_claims.model_copy(update={"requires_photo_evidence": False})
    policy = POLICY.model_copy(update={"damage_claims": claims})
    request = refund(items=(item(),), reason=RefundReason.DAMAGED)

    assert decide_refund(request, ZERO, NOW, policy).route is Route.AUTO


# --- R11 ownership (defense in depth; tools return NOT_FOUND first) ----------------------


def test_another_customers_order_is_refused() -> None:
    with pytest.raises(OwnershipError):
        decide_refund(refund(the_order=order(customer_id="C-102")), ZERO, NOW, POLICY)


def test_an_item_from_another_order_is_refused() -> None:
    with pytest.raises(OwnershipError):
        decide_refund(refund(items=(replace(item(), order_id="HP-99999"),)), ZERO, NOW, POLICY)


def test_a_refund_needs_items() -> None:
    request = replace(refund(), items=())

    with pytest.raises(ValueError, match="item"):
        decide_refund(request, ZERO, NOW, POLICY)


# --- R7 cancellation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "route"),
    [
        (OrderStatus.PLACED, Route.AUTO),
        (OrderStatus.PAID, Route.AUTO),
        (OrderStatus.FULFILLED, Route.DENY),
        (OrderStatus.SHIPPED, Route.DENY),
        (OrderStatus.CANCELLED, Route.DENY),
    ],
)
def test_cancel_only_before_shipment(status: OrderStatus, route: Route) -> None:
    decision = decide_cancellation(CUSTOMER, order(status=status, delivered_days_ago=None), POLICY)

    assert (decision.route, decision.rule_ids) == (route, ("R7",))


def test_a_shipped_order_says_why() -> None:
    the_order = order(status=OrderStatus.SHIPPED, delivered_days_ago=None)

    decision = decide_cancellation(CUSTOMER, the_order, POLICY)

    assert decision.reason == "This order is already shipped, so it can't be cancelled."


def test_cancellation_escalates_for_account_risk() -> None:
    the_order = order(status=OrderStatus.PLACED, delivered_days_ago=None)

    assert decide_cancellation(FRAUD, the_order, POLICY).route is Route.ESCALATE


def test_cancellation_checks_ownership() -> None:
    with pytest.raises(OwnershipError):
        decide_cancellation(CUSTOMER, order(customer_id="C-102"), POLICY)


# --- R8 address change -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "verified", "code"),
    [
        (OrderStatus.PAID, True, ReasonCode.ADDRESS_CHANGEABLE),
        (OrderStatus.PAID, False, ReasonCode.CODE_NOT_VERIFIED),
        (OrderStatus.FULFILLED, True, ReasonCode.ADDRESS_LOCKED),
        (OrderStatus.SHIPPED, True, ReasonCode.ADDRESS_LOCKED),
    ],
)
def test_address_change_before_fulfillment_with_a_code(
    status: OrderStatus, verified: bool, code: ReasonCode
) -> None:
    the_order = order(status=status, delivered_days_ago=None)

    decision = decide_address_change(CUSTOMER, the_order, code_verified=verified, policy=POLICY)

    assert (decision.rule_ids, decision.reason_code) == (("R8",), code)


def test_address_change_escalates_for_an_open_chargeback() -> None:
    the_order = order(status=OrderStatus.PAID, delivered_days_ago=None, chargeback_open=True)

    decision = decide_address_change(CUSTOMER, the_order, code_verified=True, policy=POLICY)

    assert decision.route is Route.ESCALATE


def test_the_code_can_be_switched_off_in_the_policy() -> None:
    rule = POLICY.address_change.model_copy(update={"requires_one_time_code": False})
    policy = POLICY.model_copy(update={"address_change": rule})
    the_order = order(status=OrderStatus.PLACED, delivered_days_ago=None)

    assert decide_address_change(CUSTOMER, the_order, code_verified=False, policy=policy).route is (
        Route.AUTO
    )


def test_address_change_checks_ownership() -> None:
    with pytest.raises(OwnershipError):
        decide_address_change(
            CUSTOMER, order(customer_id="C-102"), code_verified=True, policy=POLICY
        )


# --- R10 goodwill credit -----------------------------------------------------------------


def credit(
    amount: str,
    days_since_grant: float | None = None,
    *,
    customer: Customer = CUSTOMER,
    the_order: Order | None = None,
) -> CreditRequest:
    last = None if days_since_grant is None else NOW - timedelta(days=days_since_grant)
    return CreditRequest(
        customer=customer, amount=Decimal(amount), last_grant_at=last, order=the_order
    )


@pytest.mark.parametrize(
    ("request_", "code"),
    [
        (credit("10.00"), ReasonCode.CREDIT_ALLOWED),
        (credit("15.00"), ReasonCode.CREDIT_ALLOWED),
        (credit("15.01"), ReasonCode.CREDIT_ABOVE_MAX),
        (credit("10.00", days_since_grant=30), ReasonCode.CREDIT_TOO_SOON),
        (credit("10.00", days_since_grant=90 - 1 / 86_400), ReasonCode.CREDIT_TOO_SOON),
        (credit("10.00", days_since_grant=90), ReasonCode.CREDIT_ALLOWED),
    ],
    ids=["10", "15.00", "15.01", "30-days", "just-under-90-days", "exactly-90-days"],
)
def test_goodwill_credit_limits(request_: CreditRequest, code: ReasonCode) -> None:
    decision = decide_goodwill_credit(request_, NOW, POLICY)

    assert (decision.rule_ids, decision.reason_code) == (("R10",), code)


def test_credit_above_the_maximum_names_it() -> None:
    decision = decide_goodwill_credit(credit("20.00"), NOW, POLICY)

    assert decision.reason == "Goodwill store credit can be at most 15.00."


def test_credit_escalates_for_account_risk_and_a_charged_back_order() -> None:
    charged_back = order(chargeback_open=True)

    assert decide_goodwill_credit(credit("5.00", customer=FRAUD), NOW, POLICY).route is (
        Route.ESCALATE
    )
    assert decide_goodwill_credit(credit("5.00", the_order=charged_back), NOW, POLICY).route is (
        Route.ESCALATE
    )


def test_credit_checks_ownership_and_a_positive_amount() -> None:
    with pytest.raises(OwnershipError):
        decide_goodwill_credit(credit("5.00", the_order=order(customer_id="C-102")), NOW, POLICY)
    with pytest.raises(ValueError, match="positive"):
        decide_goodwill_credit(credit("0"), NOW, POLICY)


# --- config and texts --------------------------------------------------------------------


def test_every_reason_code_has_customer_safe_text() -> None:
    assert set(REASON_TEXT) == set(ReasonCode)


def test_the_policy_file_loads_with_its_version() -> None:
    policy = load_policy(Path(__file__).parents[3] / "policies" / "2026-11-01.yaml")

    assert policy.policy_version == "2026-11-01"
    assert policy.refunds.auto_approve_limit == Decimal("50.00")
    assert policy.approvals is None


def test_the_current_policy_adds_only_the_approval_lifetimes() -> None:
    previous = load_policy(Path(__file__).parents[3] / "policies" / "2026-11-01.yaml")
    current = load_policy()

    assert current.policy_version == "2026-12-22"
    assert current.approvals is not None
    assert (current.approvals.token_ttl_hours, current.approvals.pending_ttl_hours) == (24, 24)
    unchanged = current.model_dump(exclude={"policy_version", "approvals"})
    assert unchanged == previous.model_dump(exclude={"policy_version", "approvals"})


# --- risk-flagged conversations (#24, design §8.5) -------------------------------------------


def test_a_risk_flag_sends_an_otherwise_automatic_refund_to_a_specialist() -> None:
    request = refund("24.00", items=(item("900.00"),))
    assert decide(request)[0] is Route.AUTO

    flagged = replace(request, risk_flagged=True)
    assert decide(flagged) == (Route.APPROVAL, ("R5",), ReasonCode.RISK_REVIEW)


def test_a_risk_flag_keeps_the_claim_rule_and_never_loosens_a_decision() -> None:
    lamp = refund("24.00", items=(item("900.00", photo=True),), reason=RefundReason.DAMAGED)
    assert decide(replace(lamp, risk_flagged=True))[1] == ("R9", "R5")
    big = replace(refund("120.00", items=(item("900.00"),)), risk_flagged=True)
    assert decide(big) == (Route.APPROVAL, ("R5",), ReasonCode.NEEDS_APPROVAL)
    huge = replace(refund("600.00", items=(item("900.00"),)), risk_flagged=True)
    assert decide(huge)[0] is Route.ESCALATE
    late = replace(refund(the_order=order(delivered_days_ago=31)), risk_flagged=True)
    assert decide(late)[0] is Route.DENY


def test_a_risk_flag_sends_goodwill_credit_to_a_human() -> None:
    decision = decide_goodwill_credit(replace(credit("5.00"), risk_flagged=True), NOW, POLICY)
    assert (decision.route, decision.rule_ids, decision.reason_code) == (
        Route.ESCALATE,
        ("R6",),
        ReasonCode.RISK_REVIEW,
    )
    too_much = decide_goodwill_credit(replace(credit("20.00"), risk_flagged=True), NOW, POLICY)
    assert too_much.route is Route.DENY
