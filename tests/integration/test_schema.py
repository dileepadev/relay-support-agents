"""Apply the draft schema to a real Postgres and load the five fixture customers into it.

Runs when TEST_DATABASE_URL points at a disposable database (CI starts one; locally use
`make up` and see CONTRIBUTING.md). Each test uses its own schema and drops it afterwards.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_rows

SCHEMA_SQL = Path(__file__).parents[2] / "src/relay_support_agents/db/schema.sql"
DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not set"),
]


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    assert DATABASE_URL
    schema = sql.Identifier(f"test_{uuid.uuid4().hex[:12]}")
    with psycopg.connect(DATABASE_URL, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        connection.execute(sql.SQL("SET search_path TO {}").format(schema))
        try:
            connection.execute(SCHEMA_SQL.read_text(encoding="utf-8").encode())
            yield connection
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


REUSED_IDEMPOTENCY_KEY = (
    "INSERT INTO refunds (id, order_id, amount, reason, status, idempotency_key, policy_version)"
    " VALUES ('RF-9', 'HP-10101', 1, 'late', 'completed', 'seed-rf-1001', '2026-11-01')"
)


def insert_fixtures(conn: psycopg.Connection, now: datetime) -> None:
    for table, rows in resolve_rows(load_fixture_set(), now).items():
        for row in rows:
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, row)),
                sql.SQL(", ").join(sql.Placeholder() * len(row)),
            )
            conn.execute(query, list(row.values()))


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
    }

    assert tables == {
        "customers", "addresses", "address_drafts", "products", "orders", "order_items",
        "payments", "shipments", "refunds", "approvals", "store_credits", "tickets", "reviews",
        "help_articles", "conversations", "handoffs", "feature_flags", "audit_log",
    }  # fmt: skip


def test_fixtures_load_and_satisfy_every_constraint(conn: psycopg.Connection) -> None:
    insert_fixtures(conn, datetime.now(UTC))

    assert scalar(conn, "SELECT count(*) FROM customers") == 5
    assert scalar(conn, "SELECT count(*) FROM orders") == 14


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
