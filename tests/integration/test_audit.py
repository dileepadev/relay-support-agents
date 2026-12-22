"""The audit chain in Postgres: app roles append, tampering is caught, appends don't fork."""

import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from relay_support_agents.db import verify_audit
from relay_support_agents.domain.audit import (
    ActorType,
    AuditEntry,
    append,
    hash_args,
    read_chain,
    verify_chain,
)

MCP = "relay_support_agents_mcp"
T0 = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


def entry(n: int) -> AuditEntry:
    return AuditEntry(
        ts=T0 + timedelta(seconds=n),
        actor_type=ActorType.AGENT,
        actor_id="agent:support",
        action="get_order",
        args_hash=hash_args({"order_id": f"HP-{10100 + n}"}),
        result_code="OK",
    )


@pytest.fixture
def app_conn(schema: str) -> Iterator[psycopg.Connection]:
    """A connection acting as the MCP server's role."""
    url = os.environ["TEST_DATABASE_URL"]
    with psycopg.connect(url, autocommit=True, options=f"-csearch_path={schema}") as conn:
        conn.execute(f"SET ROLE {MCP}".encode())
        yield conn


def test_the_app_role_appends_a_verifiable_chain(app_conn: psycopg.Connection) -> None:
    for n in range(5):
        append(app_conn, entry(n))

    rows = read_chain(app_conn)

    assert [row.entry for row in rows] == [entry(n) for n in range(5)]
    assert verify_chain(rows).ok


def test_tampering_by_the_owner_is_reported_at_the_first_broken_row(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    ids = [append(app_conn, entry(n)).id for n in range(5)]

    conn.execute(b"UPDATE audit_log SET result_code = 'DENIED' WHERE id = %s", (ids[2],))
    check = verify_chain(read_chain(conn))

    assert (check.first_broken_id, check.rows_checked) == (ids[2], 3)


def test_concurrent_appends_never_fork_the_chain(schema: str, conn: psycopg.Connection) -> None:
    url = os.environ["TEST_DATABASE_URL"]
    errors: list[BaseException] = []

    def writer(offset: int) -> None:
        try:
            with psycopg.connect(url, autocommit=True, options=f"-csearch_path={schema}") as c:
                c.execute(f"SET ROLE {MCP}".encode())
                for n in range(10):
                    append(c, entry(offset + n))
        except BaseException as error:  # surfaced by the assert below
            errors.append(error)

    threads = [threading.Thread(target=writer, args=(100 * t,)) for t in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    rows = read_chain(conn)
    assert not errors
    assert len(rows) == 40
    assert len({row.prev_hash for row in rows}) == 40
    assert verify_chain(rows).ok


def test_make_verify_audit_exits_1_at_a_broken_link(
    schema: str,
    app_conn: psycopg.Connection,
    conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = os.environ["TEST_DATABASE_URL"]
    monkeypatch.setenv("MIGRATION_DATABASE_URL", f"{url}?options=-csearch_path%3D{schema}")
    first = append(app_conn, entry(1))
    append(app_conn, entry(2))

    assert verify_audit.main() == 0
    conn.execute(b"UPDATE audit_log SET actor_id = 'agent:actions' WHERE id = %s", (first.id,))
    assert verify_audit.main() == 1
