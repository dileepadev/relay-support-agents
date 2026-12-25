"""The migrated schema accepts the fixtures and rejects invalid rows (conftest migrates it)."""

from datetime import UTC, datetime

import psycopg
import pytest

from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_rows
from relay_support_agents.db.seed.load import insert_rows

REUSED_IDEMPOTENCY_KEY = (
    "INSERT INTO refunds (id, order_id, amount, reason, status, idempotency_key, policy_version)"
    " VALUES ('RF-9', 'HP-10101', 1, 'late', 'completed', 'seed-rf-1001', '2026-11-01')"
)


def insert_fixtures(conn: psycopg.Connection, now: datetime) -> None:
    for table, rows in resolve_rows(load_fixture_set(), now).items():
        insert_rows(conn, table, rows)


def scalar(conn: psycopg.Connection, query: str) -> object:
    row = conn.execute(query.encode()).fetchone()
    assert row is not None
    return row[0]


def test_schema_creates_every_table_in_the_issue(conn: psycopg.Connection) -> None:
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
        )
    } - {"alembic_version"}

    assert tables == {
        "customers", "addresses", "address_drafts", "products", "orders", "order_items",
        "payments", "shipments", "refunds", "approvals", "store_credits", "tickets", "reviews",
        "help_articles", "conversations", "handoffs", "feature_flags", "audit_log",
        # Migration 0004 (#16): stored write results and one-time-code checks.
        "tool_results", "secure_input_requests",
        # Migration 0007 (#21): LangGraph's checkpointer tables.
        "checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations",
        # Migration 0008 (#45): spend per day for the budget cap.
        "daily_spend",
        # Migration 0009 (#46): where the audit chain starts after retention pruned it.
        "audit_anchor",
    }  # fmt: skip


def test_fixtures_load_and_satisfy_every_constraint(conn: psycopg.Connection) -> None:
    insert_fixtures(conn, datetime.now(UTC))

    assert scalar(conn, "SELECT count(*) FROM customers") == 6
    assert scalar(conn, "SELECT count(*) FROM orders") == 15


def test_24_hour_refund_total_reads_back_from_the_database(conn: psycopg.Connection) -> None:
    insert_fixtures(conn, datetime.now(UTC))

    total = scalar(
        conn,
        """
        SELECT sum(r.amount) FROM refunds r JOIN orders o ON o.id = r.order_id
        WHERE o.customer_id = 'C-102' AND r.status = 'completed'
          AND r.created_at >= now() - interval '24 hours'
        """,
    )

    assert str(total) == "45.00"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE order_items SET refunded_amount = paid_amount + 1 WHERE id = 'OI-1'",
        "INSERT INTO orders (id, customer_id, status, total, placed_at)"
        " VALUES ('HP-1', 'C-101', 'placed', 1, now())",
        "UPDATE orders SET status = 'delivered' WHERE id = 'HP-10401'",
        REUSED_IDEMPOTENCY_KEY,
    ],
    ids=["refund-above-paid", "bad-order-id", "delivered-without-date", "reused-idempotency-key"],
)
def test_constraints_reject_invalid_rows(conn: psycopg.Connection, statement: str) -> None:
    insert_fixtures(conn, datetime.now(UTC))

    with pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement.encode())
