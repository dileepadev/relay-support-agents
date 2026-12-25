"""Privacy on Postgres (#46): export one customer, delete one, and the retention job.

The API runs on a seeded trial schema with the demo scripts, so nothing is paid for.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import psycopg
import pytest

from evals.sandbox import API_ROLE, TrialDatabase
from relay_support_agents.db.retention import apply_retention
from relay_support_agents.domain.audit import verify_stored
from tests.integration.test_agent_api import client, demo_scripts, staff, start

ME = "C-101"
EXPORT = f"/v1/privacy/customers/{ME}/export"
DELETE = f"/v1/privacy/customers/{ME}"
# Each table's rows about C-101, counted independently of the export's own queries.
OWN_ROWS = {
    "addresses": "SELECT count(*) FROM addresses WHERE customer_id = %s",
    "orders": "SELECT count(*) FROM orders WHERE customer_id = %s",
    "order_items": "SELECT count(*) FROM order_items WHERE order_id IN"
    " (SELECT id FROM orders WHERE customer_id = %s)",
    "payments": "SELECT count(*) FROM payments WHERE order_id IN"
    " (SELECT id FROM orders WHERE customer_id = %s)",
    "shipments": "SELECT count(*) FROM shipments WHERE order_id IN"
    " (SELECT id FROM orders WHERE customer_id = %s)",
    "refunds": "SELECT count(*) FROM refunds WHERE order_id IN"
    " (SELECT id FROM orders WHERE customer_id = %s)",
    "store_credits": "SELECT count(*) FROM store_credits WHERE customer_id = %s",
    "conversations": "SELECT count(*) FROM conversations WHERE customer_id = %s",
    "tickets": "SELECT count(*) FROM tickets WHERE customer_id = %s",
}


def values(conn: psycopg.Connection, *, mine: bool) -> set[str]:
    """IDs, names, emails, phones, address lines and order IDs: C-101's, or everyone else's."""
    found: set[str] = set()
    queries = (
        b"SELECT id, name, email, coalesce(phone, '') FROM customers WHERE (id = %s) = %s",
        b"SELECT id, line1, '', '' FROM addresses WHERE (customer_id = %s) = %s",
        b"SELECT id, '', '', '' FROM orders WHERE (customer_id = %s) = %s",
    )
    for query in queries:
        for row in conn.execute(query, (ME, mine)):
            found.update(str(value) for value in row if value)
    return found


def others(conn: psycopg.Connection) -> set[str]:
    """Other customers' values; the generator reuses its 100 fictional phone numbers, so a
    value C-101 shares with someone else is C-101's own."""
    return values(conn, mine=False) - values(conn, mine=True)


async def refund_chat(http: Any) -> str:
    """A C-101 conversation with a transcript and a completed refund in it."""
    chat = await start(http, ME)
    asked = await chat.post("/messages", {"text": "Please refund the blanket."})
    card = next(data for event, data in asked if event == "confirmation_required")
    await chat.post(f"/confirmations/{card['action_id']}", {"confirmed": True})
    return chat.conversation_id


def test_an_export_holds_all_of_one_customers_data_and_nobody_elses(
    database: TrialDatabase,
) -> None:
    exported: dict[str, Any] = {}

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            await refund_chat(http)
            other = await start(http, "C-104")
            await other.post("/messages", {"text": "Where is my order?"})
            response = await http.get(EXPORT, headers=await staff(http))
            assert response.status_code == 200, response.text
            exported.update(response.json())

    anyio.run(run)
    with database.connect() as conn:
        for table, query in OWN_ROWS.items():
            (count,) = conn.execute(query.encode(), (ME,)).fetchone() or (0,)
            assert len(exported[table]) == count, table
        leaked = [value for value in others(conn) if value in json.dumps(exported)]
    assert exported["customer"]["email"] == "maya.okonkwo@example.com"
    assert exported["refunds"]
    assert exported["transcripts"][0]["transcript"]
    assert "blanket" in json.dumps(exported["transcripts"])
    assert not leaked
    assert all("decided_by" not in row for row in exported["approvals"])


def test_a_deletion_anonymizes_the_customer_and_the_audit_chain_still_verifies(
    database: TrialDatabase,
) -> None:
    ids: list[str] = []

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            conversation_id = await refund_chat(http)
            ids.append(conversation_id)
            headers = await staff(http)
            response = await http.delete(DELETE, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json()["conversations"] == 1
            again = await http.delete(DELETE, headers=headers)
            assert again.status_code == 200  # safe to repeat

            view = await http.get(f"/v1/conversations/{conversation_id}", headers=headers)
            assert view.json()["transcript"] == []
            refused = await http.post("/v1/conversations", json={"persona": ME})
            assert refused.status_code == 410
            missing = await http.delete("/v1/privacy/customers/C-999", headers=headers)
            assert missing.status_code == 404

    anyio.run(run)
    with database.connect() as conn:
        customer = conn.execute(
            b"SELECT name, email, phone, deleted_at IS NOT NULL FROM customers WHERE id = %s",
            (ME,),
        ).fetchone()
        address = conn.execute(
            b"SELECT line1, city FROM addresses WHERE customer_id = %s", (ME,)
        ).fetchone()
        refunds = conn.execute(
            b"SELECT count(*) FROM refunds r JOIN orders o ON o.id = r.order_id"
            b" WHERE o.customer_id = %s",
            (ME,),
        ).fetchone()
        checkpoints = conn.execute(
            b"SELECT count(*) FROM checkpoints WHERE thread_id = %s", (ids[0],)
        ).fetchone()
        actions = [row[0] for row in conn.execute(b"SELECT action FROM audit_log ORDER BY id")]
        check = verify_stored(conn)
    assert customer == ("Deleted customer", "deleted-C-101@deleted.invalid", None, True)
    assert address == ("[deleted]", "[deleted]")
    assert refunds == (1,)  # the business record stays
    assert checkpoints == (0,)
    assert actions.count("privacy_delete") == 2
    assert check.ok
    assert check.rows_checked == len(actions)


def test_the_api_role_still_cant_edit_customers_itself(database: TrialDatabase) -> None:
    with database.connect(API_ROLE) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(b"UPDATE addresses SET line1 = '1 Other Street' WHERE customer_id = 'C-101'")


def test_only_staff_can_export_or_delete(database: TrialDatabase) -> None:
    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, ME)
            assert (await http.get(EXPORT, headers=chat.auth)).status_code == 403
            assert (await http.delete(DELETE, headers=chat.auth)).status_code == 403
            assert (await http.get(EXPORT)).status_code == 401

    anyio.run(run)


def test_retention_deletes_old_transcripts_and_keeps_the_chain_verifiable(
    database: TrialDatabase,
) -> None:
    ids: list[str] = []

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            ids.append(await refund_chat(http))
            other = await start(http, "C-104")  # a second, newer conversation
            await other.post("/messages", {"text": "Where is my order?"})
            ids.append(other.conversation_id)

    anyio.run(run)
    now = datetime.now(UTC)
    with database.connect() as conn:
        conn.execute(
            b"UPDATE conversations SET started_at = %s WHERE id = %s",
            (now - timedelta(days=31), ids[0]),
        )
        done = apply_retention(conn, now)
        kept = conn.execute(b"SELECT DISTINCT thread_id FROM checkpoints").fetchall()
        closed = conn.execute(
            b"SELECT status, transcript_deleted_at IS NOT NULL FROM conversations WHERE id = %s",
            (ids[0],),
        ).fetchone()
        again = apply_retention(conn, now)
        a_year_on = apply_retention(conn, now + timedelta(days=400))
        audit_left = conn.execute(b"SELECT count(*) FROM audit_log").fetchone()
        check = verify_stored(conn)
    assert (done.transcripts, done.audit_rows) == (1, 0)
    assert kept == [(ids[1],)]
    assert closed == ("closed", True)
    assert (again.transcripts, again.audit_rows) == (0, 0)
    assert a_year_on.transcripts == 1
    assert a_year_on.audit_rows > 0
    assert audit_left == (1,)  # the newest row stays, so appends carry on from it
    assert check.ok


def test_the_console_lists_show_no_names_emails_phones_or_addresses(
    database: TrialDatabase,
) -> None:
    shown: list[Any] = []

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, "C-104")
            asked = await chat.post("/messages", {"text": "My lamp arrived broken."})
            card = next(data for event, data in asked if event == "confirmation_required")
            await chat.post(f"/confirmations/{card['action_id']}", {"confirmed": True})
            headers = await staff(http)
            queue = (await http.get("/v1/approvals?status=pending", headers=headers)).json()
            detail = await http.get(f"/v1/approvals/{queue[0]['approval_id']}", headers=headers)
            audit = await http.get("/v1/audit?customer_id=C-104", headers=headers)
            shown.extend([queue, detail.json()["order"], detail.json()["signals"], audit.json()])

    anyio.run(run)
    with database.connect() as conn:
        personal = conn.execute(
            b"SELECT c.name, c.email, c.phone, a.line1 FROM customers c"
            b" JOIN addresses a ON a.customer_id = c.id WHERE c.id = 'C-104'"
        ).fetchone()
    assert personal is not None
    assert shown[0]
    assert not [value for value in personal if value and value in json.dumps(shown)]
