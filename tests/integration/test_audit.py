"""The audit chain in Postgres: app roles append, tampering is caught, appends don't fork."""

import json
import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from relay_support_agents.db import retention, verify_audit
from relay_support_agents.domain.audit import (
    GENESIS_HASH,
    ActorType,
    AuditEntry,
    Head,
    append,
    hash_args,
    head,
    prune_before,
    read_chain,
    verify_chain,
    verify_stored,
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


def test_pruning_keeps_the_rest_of_the_chain_verifiable(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    ids = [append(app_conn, entry(n)).id for n in range(6)]

    pruned = prune_before(conn, T0 + timedelta(seconds=3), T0 + timedelta(days=400))

    assert pruned == 3
    assert [row.id for row in read_chain(conn)] == ids[3:]
    assert verify_stored(conn).ok
    append(app_conn, entry(9))  # appending carries on from the newest row
    conn.execute(b"SET ROLE relay_support_agents_api")  # the ops console's check
    assert verify_stored(conn).ok


def test_pruning_never_deletes_the_newest_row(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    ids = [append(app_conn, entry(n)).id for n in range(3)]

    assert prune_before(conn, T0 + timedelta(days=1), T0 + timedelta(days=400)) == 2
    assert [row.id for row in read_chain(conn)] == ids[2:]
    assert prune_before(conn, T0 + timedelta(days=1), T0 + timedelta(days=400)) == 0
    assert verify_stored(conn).ok


def test_the_app_roles_cant_prune(app_conn: psycopg.Connection) -> None:
    append(app_conn, entry(1))
    append(app_conn, entry(2))

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        prune_before(app_conn, T0 + timedelta(days=1), T0 + timedelta(days=400))


@pytest.fixture
def owner_url(schema: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point `make verify-audit` and `make retention` at the test's schema."""
    url = os.environ["TEST_DATABASE_URL"]
    monkeypatch.setenv("MIGRATION_DATABASE_URL", f"{url}?options=-csearch_path%3D{schema}")


@pytest.mark.usefixtures("owner_url")
def test_removing_the_newest_rows_fails_against_a_recorded_head(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    ids = [append(app_conn, entry(n)).id for n in range(4)]
    recorded = head(conn)
    assert recorded is not None
    assert recorded.row_id == ids[-1]

    conn.execute(b"DELETE FROM audit_log WHERE id >= %s", (ids[2],))

    assert verify_stored(conn).ok  # the chain alone can't tell
    check = verify_stored(conn, recorded)
    assert check.first_broken_id == ids[-1]
    assert check.problem == f"row {ids[-1]}, the recorded head, is missing"
    assert verify_audit.main() == 0
    assert verify_audit.main(["--head", str(recorded)]) == 1


@pytest.mark.usefixtures("owner_url")
def test_moving_the_anchor_past_stored_rows_doesnt_hide_removed_rows(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    ids = [append(app_conn, entry(n)).id for n in range(4)]
    recorded = head(conn)
    assert recorded is not None

    conn.execute(b"DELETE FROM audit_log WHERE id >= %s", (ids[2],))
    conn.execute(
        b"INSERT INTO audit_anchor (id, row_id, row_hash, pruned_at) VALUES (1, %s, %s, now())",
        (ids[-1] + 1, GENESIS_HASH),
    )

    check = verify_stored(conn, recorded)
    assert not check.ok
    assert check.problem is not None
    assert "isn't before row" in check.problem
    assert verify_audit.main(["--head", str(recorded)]) == 1


@pytest.mark.usefixtures("owner_url")
def test_a_head_retention_pruned_later_and_an_intact_chain_still_verify(
    app_conn: psycopg.Connection, conn: psycopg.Connection
) -> None:
    append(app_conn, entry(1))
    row = append(app_conn, entry(2))
    recorded = Head(row.id, row.row_hash)
    for n in range(3, 6):
        append(app_conn, entry(n))
    assert verify_audit.main(["--head", str(recorded)]) == 0

    assert prune_before(conn, T0 + timedelta(seconds=4), T0 + timedelta(days=400)) == 3
    assert verify_stored(conn, recorded).ok
    assert verify_audit.main(["--head", str(recorded)]) == 0


@pytest.mark.usefixtures("owner_url")
def test_the_retention_job_logs_the_head_where_verify_audit_can_use_it(
    app_conn: psycopg.Connection, conn: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    for n in range(3):
        append(app_conn, entry(n))

    assert retention.main() == 0

    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    [logged] = [line for line in lines if line["message"] == "audit head"]
    assert Head.parse(logged["audit_head"]) == head(conn)
    assert "audit_anchor" in logged  # None until retention prunes
    assert verify_audit.main(["--head", logged["audit_head"]]) == 0
