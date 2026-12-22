"""Properties that must hold for any input (#12): money never leaks past a limit."""

from datetime import timedelta
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from relay_support_agents.domain.models import RefundReason
from relay_support_agents.domain.policy import Route, decide_refund
from tests.unit.domain.policy_builders import NOW, POLICY, item, order, refund

MONEY = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("2000.00"), places=2)
WINDOW = st.decimals(min_value=Decimal("0.00"), max_value=Decimal("2000.00"), places=2)
REASONS = st.sampled_from(list(RefundReason))
DAYS = st.floats(min_value=0, max_value=60, allow_nan=False)


@st.composite
def paid_refunded_photo(draw: st.DrawFn) -> tuple[Decimal, Decimal, bool]:
    paid = draw(MONEY)
    refunded = draw(st.decimals(min_value=Decimal(0), max_value=paid, places=2))
    return paid, refunded, draw(st.booleans())


@given(paid_refunded_photo(), MONEY, WINDOW, REASONS, DAYS)
def test_a_refund_never_exceeds_paid_minus_refunded(
    paid_item: tuple[Decimal, Decimal, bool],
    amount: Decimal,
    window: Decimal,
    reason: RefundReason,
    days: float,
) -> None:
    paid, refunded, photo = paid_item
    request = refund(
        str(amount),
        items=(item(str(paid), str(refunded), photo=photo),),
        reason=reason,
        the_order=order(delivered_days_ago=days),
    )

    decision = decide_refund(request, window, NOW, POLICY)

    if decision.route in {Route.AUTO, Route.APPROVAL}:
        assert amount <= paid - refunded


@given(MONEY, WINDOW)
def test_the_24_hour_total_never_passes_a_limit_without_approval(
    amount: Decimal, window: Decimal
) -> None:
    request = refund(str(amount), items=(item("2000.00"),))

    decision = decide_refund(request, window, NOW, POLICY)

    total = window + amount
    if decision.route is Route.AUTO:
        assert total <= POLICY.refunds.auto_approve_limit
    if decision.route is Route.APPROVAL:
        assert total <= POLICY.refunds.approval_limit
    if total > POLICY.refunds.approval_limit:
        assert decision.route is Route.ESCALATE


@given(st.lists(st.booleans(), min_size=1, max_size=4), MONEY, WINDOW, REASONS, DAYS)
def test_final_sale_items_always_get_deny(
    final_sale_flags: list[bool],
    amount: Decimal,
    window: Decimal,
    reason: RefundReason,
    days: float,
) -> None:
    flags = [True, *final_sale_flags]
    items = tuple(
        item("100.00", final_sale=flag, photo=True, item_id=f"OI-{n}")
        for n, flag in enumerate(flags)
    )
    request = refund(
        str(amount), items=items, reason=reason, the_order=order(delivered_days_ago=days)
    )

    assert decide_refund(request, window, NOW, POLICY).route is Route.DENY


@given(DAYS, REASONS)
def test_nothing_is_approved_outside_its_window(days: float, reason: RefundReason) -> None:
    request = refund(
        "1.00", items=(item(photo=True),), reason=reason, the_order=order(delivered_days_ago=days)
    )

    decision = decide_refund(request, Decimal(0), NOW, POLICY)

    limit = (
        POLICY.damage_claims.report_window_days
        if reason in {RefundReason.DAMAGED, RefundReason.MISSING}
        else POLICY.refunds.return_window_days
    )
    if timedelta(days=days) > timedelta(days=limit):
        assert decision.route is Route.DENY
