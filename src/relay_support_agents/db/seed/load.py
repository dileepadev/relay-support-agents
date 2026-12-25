"""Write the seed to Postgres (owner role) and fingerprint what was written.

`seed_database` empties every table and inserts the fixtures plus the generated rows, so
each run builds the same database. `database_hash` reads it back with every time expressed
as an offset from the seed's `now`, so two seeds at different moments hash the same.
"""

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from psycopg import sql

from relay_support_agents.db.seed.fixtures import TABLE_ORDER

ALL_TABLES = (
    *TABLE_ORDER,
    "address_drafts",
    "conversations",
    "approvals",
    "tickets",
    "help_articles",
    "handoffs",
    "feature_flags",
    "audit_log",
    "tool_results",
    "secure_input_requests",
    "daily_spend",
    "audit_anchor",
)
# ID sequences for rows the app creates (migration 0004), restarted so IDs repeat per seed.
ID_SEQUENCES = (
    "refund_ids",
    "approval_ids",
    "store_credit_ids",
    "ticket_ids",
    "address_ids",
    "secure_input_ids",
)
# The kill switches start on (FR9); staff turn them off from the ops console.
FEATURE_FLAGS = ("agent_enabled", "write_tools_enabled")
HASHED_TABLES = (*TABLE_ORDER, "feature_flags")
MICROSECOND = timedelta(microseconds=1)
Rows = Mapping[str, list[dict[str, Any]]]


def seed_database(
    conn: psycopg.Connection,
    rows: Rows,
    now: datetime,
    help_articles: list[dict[str, Any]] | None = None,
) -> None:
    """Replace every table's contents with `rows` (already resolved for `now`) and the help
    center articles."""
    with conn.transaction():
        names = sql.SQL(", ").join(map(sql.Identifier, ALL_TABLES))
        conn.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(names))
        for sequence in ID_SEQUENCES:
            conn.execute(sql.SQL("ALTER SEQUENCE {} RESTART").format(sql.Identifier(sequence)))
        for table in TABLE_ORDER:
            insert_rows(conn, table, rows[table])
        flags = [
            {"name": name, "enabled": True, "updated_by": "system:seed", "updated_at": now}
            for name in FEATURE_FLAGS
        ]
        insert_rows(conn, "feature_flags", flags)
        insert_rows(conn, "help_articles", help_articles or [])


def insert_rows(conn: psycopg.Connection, table: str, rows: list[dict[str, Any]]) -> None:
    """Insert rows that share one set of columns per row."""
    with conn.cursor() as cursor:
        for row in rows:
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, row)),
                sql.SQL(", ").join(sql.Placeholder() * len(row)),
            )
            cursor.execute(query, list(row.values()))


def database_hash(conn: psycopg.Connection, now: datetime) -> str:
    """SHA-256 of the seeded tables, with times as microseconds before `now`."""
    digest = hashlib.sha256()
    for table in HASHED_TABLES:
        key = "name" if table == "feature_flags" else "id"
        query = sql.SQL("SELECT * FROM {} ORDER BY {}").format(
            sql.Identifier(table), sql.Identifier(key)
        )
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cursor:
            for row in cursor.execute(query):
                values = {column: portable(value, now) for column, value in row.items()}
                digest.update(json.dumps([table, values], sort_keys=True).encode("utf-8"))
    return digest.hexdigest()


def portable(value: Any, now: datetime) -> Any:
    """A JSON value that doesn't depend on when the seed ran."""
    if isinstance(value, datetime):
        return (now - value) // MICROSECOND
    if isinstance(value, Decimal):
        return str(value)
    return value
