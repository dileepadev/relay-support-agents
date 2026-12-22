"""The app roles get exactly their grants: audit_log is INSERT and SELECT only (design §9)."""

from datetime import UTC, datetime

import psycopg
import pytest

from tests.integration.test_schema import insert_fixtures

MCP, API = "relay_support_agents_mcp", "relay_support_agents_api"
AUDIT_INSERT = (
    "INSERT INTO audit_log (actor_type, actor_id, action, args_hash, result_code, prev_hash,"
    " row_hash) VALUES ('agent', 'agent:support', 'get_order', repeat('0', 64), 'OK',"
    " repeat('0', 64), repeat('0', 64))"
)


def as_role(conn: psycopg.Connection, role: str, statement: str) -> None:
    conn.execute(f"SET ROLE {role}".encode())
    try:
        conn.execute(statement.encode())
    finally:
        conn.execute(b"RESET ROLE")


@pytest.mark.parametrize("role", [MCP, API])
def test_app_roles_can_append_to_and_read_the_audit_log(
    conn: psycopg.Connection, role: str
) -> None:
    as_role(conn, role, AUDIT_INSERT)
    as_role(conn, role, "SELECT count(*) FROM audit_log")


@pytest.mark.parametrize("role", [MCP, API])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET result_code = 'TAMPERED'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ],
    ids=["update", "delete", "truncate"],
)
def test_app_roles_cannot_change_the_audit_log(
    conn: psycopg.Connection, role: str, statement: str
) -> None:
    conn.execute(AUDIT_INSERT.encode())

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role(conn, role, statement)


def test_only_the_mcp_role_writes_domain_tables(conn: psycopg.Connection) -> None:
    insert_fixtures(conn, datetime.now(UTC))
    cancel = "UPDATE orders SET status = 'cancelled' WHERE id = 'HP-10401'"

    as_role(conn, MCP, cancel)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role(conn, API, cancel)
    as_role(conn, API, "SELECT count(*) FROM orders")


def test_the_api_role_owns_conversations_and_the_mcp_role_only_reads_them(
    conn: psycopg.Connection,
) -> None:
    insert_fixtures(conn, datetime.now(UTC))
    start = (
        "INSERT INTO conversations (id, customer_id, agent_mode, status)"
        " VALUES ('CV-1', 'C-101', 'multi', 'active')"
    )

    as_role(conn, API, start)
    as_role(conn, MCP, "SELECT count(*) FROM conversations")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role(conn, MCP, start.replace("CV-1", "CV-2"))
