"""`make seed` builds the same database every time (design §8.1; #11 acceptance)."""

from datetime import UTC, datetime, timedelta

import psycopg
from psycopg import sql

from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_tables
from relay_support_agents.db.seed.generate import SEED, combine, generate
from relay_support_agents.db.seed.load import database_hash, seed_database

TABLES = combine(load_fixture_set(), generate(SEED))


def seed_at(conn: psycopg.Connection, now: datetime) -> str:
    seed_database(conn, resolve_tables(TABLES, now), now)
    return database_hash(conn, now)


def test_seeding_twice_builds_the_same_database(conn: psycopg.Connection) -> None:
    now = datetime.now(UTC)

    first = seed_at(conn, now - timedelta(days=3, hours=5))
    second = seed_at(conn, now)

    assert first == second


def test_the_seed_has_the_sizes_in_the_issue(conn: psycopg.Connection) -> None:
    seed_at(conn, datetime.now(UTC))

    def count(table: str) -> int:
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        row = conn.execute(query).fetchone()
        assert row is not None
        return int(row[0])

    assert count("customers") == 300 + 6
    assert count("products") == 200 + 14
    assert 1_350 <= count("orders") <= 1_650
    assert count("feature_flags") == 2
