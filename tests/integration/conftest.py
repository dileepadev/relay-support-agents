"""A disposable, migrated schema per test, on the database in TEST_DATABASE_URL.

CI starts a Postgres service; locally use `make up` (see CONTRIBUTING.md). Each test gets
its own schema, migrated to head with Alembic as the owner role, and drops it afterwards.
"""

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import create_engine, pool

from evals.sandbox import TrialDatabase, seed, trial_database
from relay_support_agents.db.connection import sqlalchemy_url
from relay_support_agents.db.migrate import upgrade_to_head
from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_tables
from relay_support_agents.db.seed.generate import SEED, combine, generate
from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.db.seed.load import seed_database
from relay_support_agents.domain.policy import load_policy

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set")
    here = Path(__file__).parent
    for item in items:
        if here not in item.path.parents:
            continue
        item.add_marker(pytest.mark.integration)
        if not DATABASE_URL:
            item.add_marker(skip)


@pytest.fixture
def schema() -> Iterator[str]:
    """A new schema migrated to head; dropped after the test."""
    assert DATABASE_URL
    name = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            engine = create_engine(
                sqlalchemy_url(DATABASE_URL),
                poolclass=pool.NullPool,
                connect_args={"options": f"-csearch_path={name}"},
            )
            with engine.begin() as connection:
                upgrade_to_head(connection)
            yield name
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


@pytest.fixture
def conn(schema: str) -> Iterator[psycopg.Connection]:
    """An owner connection whose search path is the test's schema."""
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL, autocommit=True, options=f"-csearch_path={schema}") as c:
        yield c


@pytest.fixture
def seeded(conn: psycopg.Connection) -> datetime:
    """The full seed (fixtures, generated rows, help articles) in the test's schema."""
    now = datetime.now(UTC)
    tables = combine(load_fixture_set(), generate(SEED))
    seed_database(conn, resolve_tables(tables, now), now, help_article_rows(load_policy(), now))
    return now


@pytest.fixture
def mcp_connect(schema: str) -> Callable[[], AbstractContextManager[psycopg.Connection]]:
    """Connections as the MCP server's role, so the tests also check its grants."""

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        assert DATABASE_URL
        options = f"-csearch_path={schema}"
        with psycopg.connect(DATABASE_URL, autocommit=True, options=options) as c:
            c.execute("SET ROLE relay_support_agents_mcp")
            yield c

    return connect


@pytest.fixture
def database() -> Iterator[TrialDatabase]:
    """A seeded trial schema, as the eval harness builds one (the API tests)."""
    assert DATABASE_URL
    with trial_database(DATABASE_URL) as db:
        seed(db, datetime.now(UTC))
        yield db
