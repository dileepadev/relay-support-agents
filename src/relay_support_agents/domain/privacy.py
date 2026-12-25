"""One customer's data: all of it for an export, and its deletion (#46, FR11, design §15).

The export lists every row that is about the customer, with explicit columns, and nothing
about anyone else: no staff names (an approval's `decided_by`), no other customers, no audit
rows (they name staff and agents, and hold only hashes). The transcripts come from the
conversations' checkpoints, which the API reads.

Deletion anonymizes the personal fields in one call to `privacy_anonymize_customer`
(migration 0009) and leaves the business records and the audit log as they are.
"""

from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args

# Explicit columns, filtered by the customer: an approval's `decided_by` (a staff name) and
# the hashes and tokens stay out.
EXPORT: dict[str, str] = {
    "addresses": (
        "SELECT id, line1, line2, city, region, postal_code, country, is_default"
        " FROM addresses WHERE customer_id = %(customer)s ORDER BY id"
    ),
    "address_drafts": (
        "SELECT id, line1, line2, city, region, postal_code, country, status, created_at"
        " FROM address_drafts WHERE customer_id = %(customer)s ORDER BY id"
    ),
    "orders": (
        "SELECT id, status, total, currency, shipping_address_id, placed_at, delivered_at, notes"
        " FROM orders WHERE customer_id = %(customer)s ORDER BY placed_at, id"
    ),
    "order_items": (
        "SELECT i.id, i.order_id, p.name AS product, i.quantity, i.paid_amount,"
        " i.refunded_amount, i.final_sale FROM order_items i"
        " JOIN orders o ON o.id = i.order_id JOIN products p ON p.id = i.product_id"
        " WHERE o.customer_id = %(customer)s ORDER BY i.order_id, i.id"
    ),
    "payments": (
        "SELECT y.id, y.order_id, y.method, y.card_last4, y.amount, y.chargeback_status,"
        " y.created_at FROM payments y JOIN orders o ON o.id = y.order_id"
        " WHERE o.customer_id = %(customer)s ORDER BY y.id"
    ),
    "shipments": (
        "SELECT s.id, s.order_id, s.carrier, s.tracking_number, s.status, s.shipped_at,"
        " s.estimated_delivery_at, s.delivered_at FROM shipments s"
        " JOIN orders o ON o.id = s.order_id WHERE o.customer_id = %(customer)s ORDER BY s.id"
    ),
    "refunds": (
        "SELECT r.id, r.order_id, r.amount, r.reason, r.status, r.created_at FROM refunds r"
        " JOIN orders o ON o.id = r.order_id WHERE o.customer_id = %(customer)s ORDER BY r.id"
    ),
    "store_credits": (
        "SELECT id, order_id, amount, reason, created_at FROM store_credits"
        " WHERE customer_id = %(customer)s ORDER BY id"
    ),
    "conversations": (
        "SELECT id, status, started_at, ended_at, risk_flags, transcript_deleted_at"
        " FROM conversations WHERE customer_id = %(customer)s ORDER BY started_at, id"
    ),
    "tickets": (
        "SELECT id, conversation_id, reason_code, order_ids, summary, status, created_at"
        " FROM tickets WHERE customer_id = %(customer)s ORDER BY created_at, id"
    ),
    "approvals": (
        "SELECT a.id, a.conversation_id, a.action, a.payload, a.policy_trace, a.status,"
        " a.reason, a.created_at, a.decided_at FROM approvals a"
        " JOIN conversations c ON c.id = a.conversation_id"
        " WHERE c.customer_id = %(customer)s ORDER BY a.created_at, a.id"
    ),
}
CUSTOMER = (
    "SELECT id, name, email, phone, fraud_flag, created_at, deleted_at FROM customers"
    " WHERE id = %(customer)s"
)
CONVERSATIONS = "SELECT id FROM conversations WHERE customer_id = %s ORDER BY started_at, id"
TRANSCRIPTS_GONE = (
    "UPDATE conversations SET transcript_deleted_at = coalesce(transcript_deleted_at, %s)"
    " WHERE id = ANY(%s)"
)


def _rows(conn: psycopg.Connection, query: str, customer_id: str) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cursor:
        return list(cursor.execute(query, {"customer": customer_id}))


def export_customer(conn: psycopg.Connection, customer_id: str) -> dict[str, Any] | None:
    """Every stored row about the customer, by table; None if there is no such customer."""
    found = _rows(conn, CUSTOMER, customer_id)
    if not found:
        return None
    tables = {name: _rows(conn, query, customer_id) for name, query in EXPORT.items()}
    return {"customer": found[0], **tables}


def conversation_ids(conn: psycopg.Connection, customer_id: str) -> list[str]:
    return [str(row[0]) for row in conn.execute(CONVERSATIONS, (customer_id,))]


def anonymize_customer(conn: psycopg.Connection, customer_id: str, now: datetime) -> bool:
    """Replace the customer's personal fields; False if there is no such customer."""
    row = conn.execute("SELECT privacy_anonymize_customer(%s, %s)", (customer_id, now)).fetchone()
    return bool(row and row[0])


def mark_transcripts_deleted(conn: psycopg.Connection, ids: list[str], now: datetime) -> None:
    conn.execute(TRANSCRIPTS_GONE, (now, ids))


def audit_request(
    conn: psycopg.Connection, staff: str, action: str, customer_id: str, now: datetime
) -> None:
    """`privacy_export` or `privacy_delete`, with the staff member who asked."""
    append(
        conn,
        AuditEntry(
            ts=now,
            actor_type=ActorType.STAFF,
            actor_id=f"staff:{staff}",
            action=action,
            args_hash=hash_args({"customer_id": customer_id}),
            result_code="OK",
        ),
    )
