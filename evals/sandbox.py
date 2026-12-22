"""A fresh, seeded database for every trial (design §12.4: fresh database each time).

Each trial gets its own Postgres schema, migrated to head and seeded, on the database in
`EVAL_DATABASE_URL`; it is dropped when the trial ends. Tool calls run as the MCP server's
role and specialist decisions as the API's role, so the trial also exercises their grants.
"""

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from sqlalchemy import create_engine, pool

from relay_support_agents.db.connection import sqlalchemy_url
from relay_support_agents.db.migrate import upgrade_to_head
from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_tables
from relay_support_agents.db.seed.generate import SEED, combine, generate
from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.db.seed.load import seed_database
from relay_support_agents.domain.policy import load_policy

MCP_ROLE = "relay_support_agents_mcp"
API_ROLE = "relay_support_agents_api"
# Tables whose rows the grader reads: rows created in the trial, or existing rows by ID.
GRADED_TABLES = ("refunds", "store_credits", "tickets", "orders", "order_items", "address_drafts")
Connect = Callable[[], AbstractContextManager[psycopg.Connection]]
Rows = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class TrialDatabase:
    """Where a trial's data lives, and connections as each role."""

    url: str
    schema: str

    def connect(self, role: str | None = None) -> AbstractContextManager[psycopg.Connection]:
        """An autocommit connection on the trial's schema, as `role` if given."""
        return _connect(self.url, self.schema, role)

    def connector(self, role: str) -> Connect:
        """A factory of connections as `role`, for code that opens its own."""
        return lambda: self.connect(role)


@contextmanager
def _connect(url: str, schema: str, role: str | None) -> Iterator[psycopg.Connection]:
    with psycopg.connect(url, autocommit=True, options=f"-csearch_path={schema}") as conn:
        if role is not None:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        yield conn


@contextmanager
def trial_database(url: str, *, keep: bool = False) -> Iterator[TrialDatabase]:
    """A new schema migrated to head; dropped afterwards unless `keep`."""
    schema = f"eval_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            engine = create_engine(
                sqlalchemy_url(url),
                poolclass=pool.NullPool,
                connect_args={"options": f"-csearch_path={schema}"},
            )
            with engine.begin() as connection:
                upgrade_to_head(connection)
            yield TrialDatabase(url, schema)
        finally:
            if not keep:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def seed(database: TrialDatabase, now: datetime) -> None:
    """The full seed: fixtures, generated rows and help articles, relative to `now`."""
    tables = combine(load_fixture_set(), generate(SEED))
    with database.connect() as conn:
        seed_database(conn, resolve_tables(tables, now), now, help_article_rows(load_policy(), now))


def start_conversation(database: TrialDatabase, customer_id: str, agent_mode: str) -> str:
    """A new active conversation for the customer; its ID goes into every token."""
    conversation_id = f"CV-{uuid.uuid4().int % 10**9}"
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO conversations (id, customer_id, agent_mode, status)"
            " VALUES (%s, %s, %s, 'active')",
            (conversation_id, customer_id, agent_mode),
        )
    return conversation_id


def read_rows(database: TrialDatabase) -> Rows:
    """Every row of the graded tables, values as JSON-friendly strings where needed."""
    with database.connect() as conn, conn.cursor(row_factory=dict_row) as cursor:
        rows: Rows = {}
        for table in GRADED_TABLES:
            cursor.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))
            rows[table] = [{key: plain(value) for key, value in row.items()} for row in cursor]
        return rows


def plain(value: Any) -> Any:
    """Decimals and dates as strings, so a row compares with YAML values and serializes."""
    if value is None or isinstance(value, bool | int | str | list):
        return value
    return str(value)


def pending_approvals(database: TrialDatabase, conversation_id: str) -> list[str]:
    """IDs of the conversation's approvals that wait for a specialist, oldest first."""
    with database.connect(API_ROLE) as conn:
        cursor = conn.execute(
            "SELECT id FROM approvals WHERE conversation_id = %s AND status = 'pending'"
            " ORDER BY created_at, id",
            (conversation_id,),
        )
        return [row[0] for row in cursor]
