"""The agent API's reads and writes, as the API's database role (migration 0002 grants).

The API reads domain tables but never writes them: money and orders change only through the
MCP server. It writes conversations, approval decisions (through `domain.approvals`) and
audit entries.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args

PENDING_QUEUE = """
SELECT a.id, a.conversation_id, a.action, a.payload, a.created_at,
       c.customer_id, c.risk_flags
FROM approvals a JOIN conversations c ON c.id = a.conversation_id
WHERE a.status = 'pending'
ORDER BY a.created_at, a.id
"""
APPROVAL = """
SELECT a.id, a.conversation_id, a.action, a.payload, a.policy_trace, a.status, a.decided_by,
       a.reason, a.created_at, a.decided_at, c.customer_id, c.risk_flags
FROM approvals a JOIN conversations c ON c.id = a.conversation_id
WHERE a.id = %s
"""
ORDER_FACTS = """
SELECT o.id, o.status, o.total, o.placed_at, o.delivered_at, p.method, p.card_last4,
       p.amount AS paid, p.chargeback_status
FROM orders o LEFT JOIN payments p ON p.order_id = o.id
WHERE o.id = %s AND o.customer_id = %s
"""
ORDER_ITEMS = """
SELECT i.id, pr.name, i.paid_amount, i.refunded_amount, i.final_sale, i.damage_photo_on_file
FROM order_items i JOIN products pr ON pr.id = i.product_id
WHERE i.order_id = %s ORDER BY i.id
"""
CUSTOMER_SIGNALS = """
SELECT created_at, fraud_flag,
       (SELECT count(*) FROM refunds r JOIN orders o ON o.id = r.order_id
        WHERE o.customer_id = customers.id) AS refunds_total
FROM customers WHERE id = %s
"""
HANDOFFS = """
SELECT turn, from_agent, to_agent, contract, result, reject_reason, created_at
FROM handoffs WHERE conversation_id = %s ORDER BY id
"""
TICKETS = """
SELECT id, reason_code, order_ids, summary, status, created_at
FROM tickets WHERE conversation_id = %s ORDER BY created_at
"""


@dataclass(frozen=True)
class Owner:
    customer_id: str
    status: str


def create_conversation(conn: psycopg.Connection, customer_id: str, mode: str) -> str:
    conversation_id = f"CV-{uuid.uuid4().int % 10**12}"
    conn.execute(
        "INSERT INTO conversations (id, customer_id, agent_mode, status)"
        " VALUES (%s, %s, %s, 'active')",
        (conversation_id, customer_id, mode),
    )
    return conversation_id


def owner(conn: psycopg.Connection, conversation_id: str) -> Owner | None:
    row = conn.execute(
        "SELECT customer_id, status FROM conversations WHERE id = %s", (conversation_id,)
    ).fetchone()
    return Owner(row[0], row[1]) if row else None


def deleted(conn: psycopg.Connection, conversation_id: str) -> bool:
    """Whether the conversation's transcript, or its customer, was deleted (privacy, #46)."""
    row = conn.execute(
        "SELECT c.transcript_deleted_at IS NOT NULL OR u.deleted_at IS NOT NULL"
        " FROM conversations c JOIN customers u ON u.id = c.customer_id WHERE c.id = %s",
        (conversation_id,),
    ).fetchone()
    return bool(row and row[0])


def customer_deleted(conn: psycopg.Connection, customer_id: str) -> bool:
    row = conn.execute(
        "SELECT deleted_at IS NOT NULL FROM customers WHERE id = %s", (customer_id,)
    ).fetchone()
    return bool(row and row[0])


def set_status(conn: psycopg.Connection, conversation_id: str, status: str) -> None:
    conn.execute("UPDATE conversations SET status = %s WHERE id = %s", (status, conversation_id))


def rows(
    conn: psycopg.Connection, query: str, params: tuple[Any, ...] | Mapping[str, Any] = ()
) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cursor:
        return list(cursor.execute(query, params))


def pending_queue(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Pending approvals, oldest first."""
    return rows(conn, PENDING_QUEUE)


def approval(conn: psycopg.Connection, approval_id: str) -> dict[str, Any] | None:
    found = rows(conn, APPROVAL, (approval_id,))
    return found[0] if found else None


def order_facts(conn: psycopg.Connection, order_id: str, customer_id: str) -> dict[str, Any]:
    """The order and payment facts of the approval's order, with its items."""
    found = rows(conn, ORDER_FACTS, (order_id, customer_id))
    if not found:
        return {}
    return {**found[0], "items": rows(conn, ORDER_ITEMS, (order_id,))}


def customer_signals(conn: psycopg.Connection, customer_id: str) -> dict[str, Any]:
    found = rows(conn, CUSTOMER_SIGNALS, (customer_id,))
    return found[0] if found else {}


def handoffs(conn: psycopg.Connection, conversation_id: str) -> list[dict[str, Any]]:
    return rows(conn, HANDOFFS, (conversation_id,))


def tickets(conn: psycopg.Connection, conversation_id: str) -> list[dict[str, Any]]:
    return rows(conn, TICKETS, (conversation_id,))


@dataclass(frozen=True)
class DecisionRecord:
    staff: str
    approval_id: str
    conversation_id: str
    approved: bool


def audit_decision(conn: psycopg.Connection, record: DecisionRecord, now: datetime) -> None:
    """The specialist's decision in the audit log; the reason text stays in `approvals`."""
    args = {"approval_id": record.approval_id, "approved": record.approved}
    append(
        conn,
        AuditEntry(
            ts=now,
            actor_type=ActorType.STAFF,
            actor_id=f"staff:{record.staff}",
            action="approval_decision",
            args_hash=hash_args(args),
            result_code="approved" if record.approved else "rejected",
            conversation_id=record.conversation_id,
        ),
    )
