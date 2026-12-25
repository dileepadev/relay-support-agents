"""The ops console's API on Postgres (#45): kill switches, the budget cap, metrics, audit.

The graph, MCP server, policy engine and database are real; the model is scripted, so nothing
is paid for. Synthetic data only.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anyio
import httpx

from evals.sandbox import API_ROLE, TrialDatabase
from relay_support_agents.api.admin import AdminDeps
from relay_support_agents.api.switches import SwitchCache
from relay_support_agents.domain.switches import SwitchState, read_switches
from relay_support_agents.llm.scripted import ScriptedChatModel, parse_script
from tests.integration.test_agent_api import (
    LEAD,
    client,
    demo_scripts,
    first,
    staff,
    start,
    text_of,
)

ROUTE = '{{"next": "support", "intent": "{}", "reason": "classified_intent"}}'
REFUND = {"order_id": "HP-10101", "item_ids": ["OI-1"], "amount": "24.00", "reason": "changed_mind"}
LOOKUP_THEN_REFUND: dict[str, list[dict[str, Any]]] = {
    "router": [{"text": ROUTE.format("order_status")}, {"text": ROUTE.format("refund")}],
    "support": [
        {"tool_calls": [{"name": "get_order", "arguments": {"order_id": "HP-10101"}}]},
        {"output": {"kind": "reply", "reply": "Your order HP-10101 was delivered.",
                    "request": None, "escalate": None}},
        {"tool_calls": [{"name": "get_order", "arguments": {"order_id": "HP-10101"}},
                        {"name": "check_refund_eligibility", "arguments": REFUND}]},
        {"output": {"kind": "action", "reply": None, "escalate": None,
                    "request": {"action": "refund", **REFUND, "address_draft_id": None}}},
    ],
}  # fmt: skip


def scripted(raw: dict[str, list[dict[str, Any]]]) -> Callable[[str], ScriptedChatModel]:
    return lambda customer_id: ScriptedChatModel(parse_script(raw))


def no_model(customer_id: str) -> ScriptedChatModel:
    return ScriptedChatModel({})  # any model call would fail the turn


def admin_for(database: TrialDatabase, budget: str = "10", **changes: Any) -> AdminDeps:
    connect = database.connector(API_ROLE)

    def read() -> SwitchState:
        with connect() as conn:
            return read_switches(conn, datetime.now(UTC).date())

    switches = SwitchCache(read, lambda: datetime.now(UTC))
    return AdminDeps(connect=connect, switches=switches, daily_budget_usd=Decimal(budget),
                     **changes)  # fmt: skip


async def flip(http: httpx.AsyncClient, headers: dict[str, str], **body: bool) -> httpx.Response:
    return await http.post("/v1/admin/kill-switch", json=body, headers=headers)


def ticket_reason(database: TrialDatabase, ticket_id: str) -> str:
    with database.connect() as conn:
        row = conn.execute("SELECT reason_code FROM tickets WHERE id = %s", (ticket_id,)).fetchone()
    assert row is not None
    return str(row[0])


# --- US6: the kill switch demo -------------------------------------------------------------------


def test_write_tools_off_support_still_answers_and_escalation_hands_off(
    database: TrialDatabase,
) -> None:
    async def run() -> str:
        async with client(database, scripted(LOOKUP_THEN_REFUND), admin_for(database)) as http:
            refused = await flip(http, await staff(http), write_tools=False)
            assert refused.status_code == 403  # sam isn't a lead
            switched = await flip(http, await staff(http, LEAD), write_tools=False)
            assert switched.status_code == 200, switched.text
            assert switched.json()["write_tools_enabled"] is False
            assert switched.json()["updated_by"] == f"staff:{LEAD}"

            chat = await start(http, "C-101")
            answered = await chat.post("/messages", {"text": "Where is HP-10101?"})
            assert "delivered" in text_of(answered)

            refund = await chat.post("/messages", {"text": "Please refund the blanket."})
            assert "confirmation_required" not in [event for event, _ in refund]
            activity = [d["text"] for e, d in refund if e == "tool_activity"]
            assert any(text.startswith("Escalation:") for text in activity)
            return str(first(refund, "handoff")["ticket_id"])

    ticket = anyio.run(run)
    assert ticket_reason(database, ticket) == "other"
    with database.connect() as conn:
        refunds = conn.execute("SELECT count(*) FROM refunds WHERE order_id = 'HP-10101'")
        audit = conn.execute(
            "SELECT actor_id, result_code FROM audit_log WHERE action = 'kill_switch'"
        ).fetchall()
        assert refunds.fetchone() == (0,)
    assert audit == [(f"staff:{LEAD}", "write_tools_enabled=off")]


def test_the_agent_switch_and_the_budget_cap_open_tickets_without_a_model(
    database: TrialDatabase,
) -> None:
    async def run() -> tuple[str, str, dict[str, Any]]:
        async with client(database, no_model, admin_for(database, budget="5")) as http:
            lead = await staff(http, LEAD)
            assert (await flip(http, lead, agent=False)).status_code == 200
            stopped = first(await (await start(http, "C-104")).post(
                "/messages", {"text": "Hello?"}), "handoff")  # fmt: skip

            with database.connect() as conn:  # today's spend reaches the cap
                conn.execute("INSERT INTO daily_spend (day, cost_usd) VALUES (%s, 5)",
                             (datetime.now(UTC).date(),))  # fmt: skip
            assert (await flip(http, lead, agent=True)).status_code == 200
            capped = first(await (await start(http, "C-104")).post(
                "/messages", {"text": "Hello?"}), "handoff")  # fmt: skip
            view = (await http.get("/v1/admin/switches", headers=lead)).json()
            return stopped["ticket_id"], capped["ticket_id"], view

    stopped, capped, view = anyio.run(run)
    assert ticket_reason(database, stopped) == "other"
    assert ticket_reason(database, capped) == "budget_exhausted"
    assert view["agent_enabled"] is True
    assert view["agents_running"] is False
    assert view["agents_off_reason"] == "budget_exhausted"
    assert view["over_budget"] is True
    assert view["can_change"] is True


# --- the ops view and the audit view ----------------------------------------------------------


def test_metrics_and_the_audit_filters_after_a_refund(database: TrialDatabase) -> None:
    async def run() -> tuple[dict[str, Any], list[Any], list[Any]]:
        async with client(database, demo_scripts, admin_for(database)) as http:
            chat = await start(http, "C-101")
            asked = await chat.post("/messages", {"text": "Please refund the blanket."})
            shown = first(asked, "confirmation_required")
            await chat.post(f"/confirmations/{shown['action_id']}", {"confirmed": True})
            headers = await staff(http)
            metrics = (await http.get("/v1/admin/metrics", headers=headers)).json()
            by_customer = (await http.get("/v1/audit?customer_id=C-101", headers=headers)).json()
            by_tool = (await http.get("/v1/audit?tool=request_refund", headers=headers)).json()
            return metrics, by_customer, by_tool

    metrics, by_customer, by_tool = anyio.run(run)
    assert metrics["conversations"] == 1
    assert metrics["containment_rate"] == 1.0
    assert metrics["escalation_rate"] == 0.0
    assert metrics["tools"]["calls"] == 3  # get_order, check_refund_eligibility, request_refund
    assert metrics["tools"]["error_rate"] == 0.0
    assert metrics["daily_budget_usd"] == "10"
    assert {row["action"] for row in by_customer} >= {"get_order", "request_refund"}
    assert [(row["action"], row["result_code"]) for row in by_tool] == [("request_refund", "OK")]


def test_the_verify_button_reports_a_tampered_row(database: TrialDatabase) -> None:
    async def verify(http: httpx.AsyncClient) -> dict[str, Any]:
        response = await http.post("/v1/admin/audit/verify", headers=await staff(http))
        assert response.status_code == 200, response.text
        return dict(response.json())

    async def run() -> tuple[dict[str, Any], dict[str, Any], int]:
        async with client(database, demo_scripts, admin_for(database)) as http:
            chat = await start(http, "C-101")
            await chat.post("/messages", {"text": "Please refund the blanket."})
            intact = await verify(http)
            with database.connect() as conn:  # as the owner: the app's roles can't UPDATE it
                row = conn.execute("SELECT min(id) FROM audit_log").fetchone()
                assert row is not None
                conn.execute("UPDATE audit_log SET result_code = 'POLICY_DENIED' WHERE id = %s",
                             (row[0],))  # fmt: skip
            return intact, await verify(http), int(row[0])

    intact, tampered, row_id = anyio.run(run)
    assert intact["ok"] is True
    assert intact["rows_checked"] >= 2
    assert tampered["ok"] is False
    assert tampered["first_broken_id"] == row_id
    assert tampered["problem"] == "row_hash doesn't match the row's contents"


def test_the_demo_reset_is_off_without_its_url_and_audited_with_it(
    database: TrialDatabase,
) -> None:
    resets: list[str] = []

    def fake_reseed(url: str, now: datetime) -> str:
        resets.append(url)
        return "seedhash"

    with_url = admin_for(database, reset_database_url="postgresql://owner@demo/relay",
                         reseed=fake_reseed)  # fmt: skip

    async def run() -> tuple[int, int, dict[str, Any]]:
        async with client(database, no_model, admin_for(database)) as http:
            off = await http.post("/v1/admin/reset-demo", headers=await staff(http, LEAD))
        async with client(database, no_model, with_url) as http:
            not_lead = await http.post("/v1/admin/reset-demo", headers=await staff(http))
            done = await http.post("/v1/admin/reset-demo", headers=await staff(http, LEAD))
        return off.status_code, not_lead.status_code, done.json()

    off, not_lead, done = anyio.run(run)
    assert (off, not_lead) == (503, 403)
    assert done["dataset_hash"] == "seedhash"
    assert resets == ["postgresql://owner@demo/relay"]
    with database.connect() as conn:
        audit = conn.execute(
            "SELECT actor_id, result_code FROM audit_log WHERE action = 'demo_reset'"
        ).fetchall()
    assert audit == [(f"staff:{LEAD}", "OK")]
