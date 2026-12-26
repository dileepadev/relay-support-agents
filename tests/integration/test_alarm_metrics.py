"""The alarm numbers are read as the API's role, from the rows the alarms are about (#47)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args
from relay_support_agents.observability.alarm_metrics import AlarmNumbers, read_numbers
from tests.integration.conftest import DATABASE_URL

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@pytest.fixture
def api(conn: psycopg.Connection, schema: str) -> Iterator[psycopg.Connection]:
    """A connection as the API's role, which the scheduled task uses."""
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL, autocommit=True, options=f"-csearch_path={schema}") as c:
        c.execute("SET ROLE relay_support_agents_api")
        yield c


def tool_call(conn: psycopg.Connection, minutes_ago: int, code: str) -> None:
    append(
        conn,
        AuditEntry(
            ts=NOW - timedelta(minutes=minutes_ago),
            actor_type=ActorType.AGENT,
            actor_id="agent:support",
            action="get_order",
            args_hash=hash_args({"order_id": "HP-10101"}),
            result_code=code,
            conversation_id="CV-1",
        ),
    )


def test_an_empty_store_reads_as_all_quiet(api: psycopg.Connection) -> None:
    numbers = read_numbers(api, NOW, Decimal("10"))

    assert numbers == AlarmNumbers(0.0, 0, 0, 0, 0.0)


def test_each_number_comes_from_its_rows(
    conn: psycopg.Connection, seeded: datetime, api: psycopg.Connection
) -> None:
    conn.execute(
        "INSERT INTO conversations (id, customer_id, agent_mode, status, risk_flags)"
        " VALUES ('CV-1', 'C-101', 'multi', 'active', '{injection_suspected}'),"
        " ('CV-2', 'C-104', 'multi', 'waiting_approval', '{}')"
    )
    conn.execute(
        "INSERT INTO approvals (id, conversation_id, action, payload, policy_trace, status,"
        " created_at) VALUES"
        " ('AP-1', 'CV-2', 'refund', %s, '{}', 'pending', %s),"
        " ('AP-2', 'CV-2', 'refund', %s, '{}', 'pending', %s)",
        (
            json.dumps({"order_id": "HP-10101"}),
            NOW - timedelta(minutes=45),
            json.dumps({"order_id": "HP-10101"}),
            NOW - timedelta(minutes=5),
        ),
    )
    conn.execute(
        "INSERT INTO handoffs (conversation_id, turn, from_agent, to_agent, contract, payload,"
        " result, reject_reason) VALUES ('CV-1', 1, 'support', 'code', 'ActionRequest', '{}',"
        " 'rejected', 'invalid_schema')"
    )
    tool_call(conn, 30, "INVALID_ARGUMENT")  # outside the 5-minute window
    tool_call(conn, 3, "OK")
    tool_call(conn, 2, "POLICY_DENIED")  # an answer, not an error
    tool_call(conn, 1, "INVALID_ARGUMENT")
    conn.execute("INSERT INTO daily_spend (day, cost_usd) VALUES (%s, 8.5)", (NOW.date(),))

    numbers = read_numbers(api, NOW, Decimal("10"))

    assert numbers == AlarmNumbers(
        oldest_pending_approval_minutes=45.0,
        tool_calls=3,
        tool_errors=1,
        security_events_total=2,
        daily_spend_percent_of_cap=85.0,
    )
