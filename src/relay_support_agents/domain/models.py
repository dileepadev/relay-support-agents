"""Domain facts the policy engine decides on, read from the database by the tools.

Plain, frozen values with no I/O. Tools build them from rows scoped to the token's customer
(R11); the policy engine only reads them.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class OrderStatus(StrEnum):
    """An order's lifecycle (the `orders.status` check constraint)."""

    PLACED = "placed"
    PAID = "paid"
    FULFILLED = "fulfilled"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RefundReason(StrEnum):
    """Why the customer wants a refund (the `refunds.reason` check constraint)."""

    DAMAGED = "damaged"
    MISSING = "missing"
    NOT_AS_DESCRIBED = "not_as_described"
    CHANGED_MIND = "changed_mind"
    LATE = "late"
    OTHER = "other"


class RefundStatus(StrEnum):
    """A refund's state (the `refunds.status` check constraint)."""

    COMPLETED = "completed"
    PENDING_APPROVAL = "pending_approval"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Customer:
    """The customer from the token, with their account-risk flag (R6)."""

    id: str
    fraud_flag: bool


@dataclass(frozen=True)
class Order:
    """One order; `chargeback_open` comes from its payment (R6)."""

    id: str
    customer_id: str
    status: OrderStatus
    delivered_at: datetime | None
    chargeback_open: bool


@dataclass(frozen=True)
class OrderItem:
    """One line of an order, with what was paid and already refunded on it."""

    id: str
    order_id: str
    paid_amount: Decimal
    refunded_amount: Decimal
    final_sale: bool
    damage_photo_on_file: bool

    @property
    def refundable(self) -> Decimal:
        """What can still be refunded on this item (R3)."""
        return self.paid_amount - self.refunded_amount


@dataclass(frozen=True)
class RefundRecord:
    """A past refund of the customer's, on any of their orders (for the R4 total)."""

    amount: Decimal
    status: RefundStatus
    created_at: datetime
