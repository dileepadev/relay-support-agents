"""Builders for policy-engine tests: one customer, one order, items, fixed `now`."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from relay_support_agents.domain.models import (
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    RefundReason,
    RefundRecord,
    RefundStatus,
)
from relay_support_agents.domain.policy import RefundRequest, load_policy

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
POLICY = load_policy()
CUSTOMER = Customer(id="C-101", fraud_flag=False)


def order(
    *,
    status: OrderStatus = OrderStatus.DELIVERED,
    delivered_days_ago: float | None = 5,
    chargeback_open: bool = False,
    customer_id: str = "C-101",
) -> Order:
    delivered = None if delivered_days_ago is None else NOW - timedelta(days=delivered_days_ago)
    return Order(
        id="HP-10101",
        customer_id=customer_id,
        status=status,
        delivered_at=delivered,
        chargeback_open=chargeback_open,
    )


def item(
    paid: str = "24.00",
    refunded: str = "0.00",
    *,
    final_sale: bool = False,
    photo: bool = False,
    item_id: str = "OI-1",
) -> OrderItem:
    return OrderItem(
        id=item_id,
        order_id="HP-10101",
        paid_amount=Decimal(paid),
        refunded_amount=Decimal(refunded),
        final_sale=final_sale,
        damage_photo_on_file=photo,
    )


def refund(
    amount: str | None = None,
    *,
    items: tuple[OrderItem, ...] | None = None,
    reason: RefundReason = RefundReason.CHANGED_MIND,
    the_order: Order | None = None,
    customer: Customer = CUSTOMER,
) -> RefundRequest:
    return RefundRequest(
        customer=customer,
        order=the_order or order(),
        items=items or (item(),),
        reason=reason,
        amount=None if amount is None else Decimal(amount),
    )


def past_refund(
    amount: str, hours_ago: float, status: RefundStatus = RefundStatus.COMPLETED
) -> RefundRecord:
    return RefundRecord(
        amount=Decimal(amount), status=status, created_at=NOW - timedelta(hours=hours_ago)
    )
