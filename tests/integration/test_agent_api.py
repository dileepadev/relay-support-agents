"""The agent API end to end on Postgres (#28): the real graph, MCP server and policy engine.

Only the model is scripted (the demo scripts in `config/scripted/`), so nothing is paid for.
"""

import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

from evals.gateway import open_mcp_server
from evals.sandbox import API_ROLE, TrialDatabase
from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.checkpoint import open_checkpointer
from relay_support_agents.agents.guards.input import InputLimits
from relay_support_agents.agents.guards.tools import Limits
from relay_support_agents.agents.mcp_client import McpEndpoint
from relay_support_agents.agents.orchestrator import build_graph
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.agents.wiring import GraphConfig
from relay_support_agents.api.admin import AdminDeps
from relay_support_agents.api.app import ApiDeps, build_api
from relay_support_agents.api.runtime import ModelSource, Runtime
from relay_support_agents.api.sessions import SessionTokens, hash_password
from relay_support_agents.api.settings import ApiSettings
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.scripted import ScriptedChatModel, parse_script, script_for
from tests.integration.conftest import DATABASE_URL

SCRIPTS = Path(__file__).parents[2] / "config" / "scripted"
CONFIG = GraphConfig(
    Budgets(Limits(12, 40), 4, Decimal("0.50"), 60.0),
    InputLimits(max_chars=2000, injection_threshold=0.6),
    10,
    ("harborandpine.example",),
    1200,
    HistoryWindow(compact_turns=8, compact_tokens=20000),
)
PASSWORD = "correct horse battery staple"  # synthetic test credential
LEAD = "lee"  # a lead may use the kill switches; "sam" may not


def api_settings() -> ApiSettings:
    return ApiSettings(
        api_session_key=SecretStr("k" * 40),
        staff_accounts={"sam": hash_password(PASSWORD), LEAD: hash_password(PASSWORD)},
        staff_leads=(LEAD,),
        demo_personas=("C-101", "C-104"),
    )


@asynccontextmanager
async def client(
    database: TrialDatabase,
    scripts: Callable[[str], ScriptedChatModel],
    admin: AdminDeps | None = None,
    reach: Callable[[McpEndpoint], McpEndpoint] = lambda endpoint: endpoint,
) -> AsyncIterator[httpx.AsyncClient]:
    """The API on the trial schema; with `admin`, the turns read its switches and budget.
    `reach` wraps the way to the MCP server (the chaos tests cut it)."""
    assert DATABASE_URL
    options = f"-csearch_path={database.schema} -crole={API_ROLE}"
    lifetimes = load_policy().approvals
    assert lifetimes is not None
    async with AsyncExitStack() as stack:
        endpoint, tokens = await stack.enter_async_context(open_mcp_server(database))
        saver = await stack.enter_async_context(open_checkpointer(DATABASE_URL, options=options))
        runtime = Runtime(
            build_graph(saver), CONFIG, reach(endpoint), tokens, database.connector(API_ROLE),
            ModelSource(None, scripts),
            admin.switches if admin else None,
            admin.daily_budget_usd if admin else None,
        )  # fmt: skip
        api = api_settings()
        deps = ApiDeps(
            runtime=runtime,
            sessions=SessionTokens(api.api_session_key, api.api_session_minutes),
            api=api,
            lifetimes=lifetimes,
            lead_minutes=30,
            listen_url=DATABASE_URL,
            injection_threshold=0.6,
            listen_options=f"-csearch_path={database.schema}",
            admin=admin,
        )
        transport = httpx.ASGITransport(app=build_api(deps))
        yield await stack.enter_async_context(
            httpx.AsyncClient(transport=transport, base_url="http://api")
        )


def demo_scripts(customer_id: str) -> ScriptedChatModel:
    return script_for(SCRIPTS, customer_id)


@dataclass
class Chat:
    http: httpx.AsyncClient
    conversation_id: str
    token: str

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def post(self, path: str, body: dict[str, Any] | None = None) -> list[tuple[str, Any]]:
        url = f"/v1/conversations/{self.conversation_id}{path}"
        response = await self.http.post(url, json=body or {}, headers=self.auth)
        assert response.status_code == 200, response.text
        return events(response.text)


def events(body: str) -> list[tuple[str, Any]]:
    found = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            found.append((lines["event"], json.loads(lines["data"])))
    return found


def first(found: list[tuple[str, Any]], name: str) -> Any:
    return next(data for event, data in found if event == name)


def text_of(found: list[tuple[str, Any]]) -> str:
    return "".join(data["text"] for event, data in found if event == "token")


async def start(http: httpx.AsyncClient, persona: str) -> Chat:
    response = await http.post("/v1/conversations", json={"persona": persona})
    assert response.status_code == 200, response.text
    body = response.json()
    return Chat(http, body["conversation_id"], body["session_token"])


async def staff(http: httpx.AsyncClient, username: str = "sam") -> dict[str, str]:
    body = {"username": username, "password": PASSWORD}
    response = await http.post("/v1/staff/session", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['session_token']}"}


# --- US1: a refund under USD 50 ----------------------------------------------------------------


def test_a_refund_under_the_limit_goes_from_card_to_receipt(database: TrialDatabase) -> None:
    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, "C-101")
            asked = await chat.post("/messages", {"text": "Please refund the blanket."})
            activity = [data["text"] for event, data in asked if event == "tool_activity"]
            assert activity == ["Support: checking your order…",
                                "Support: checking what can be refunded…"]  # fmt: skip
            shown = first(asked, "confirmation_required")
            assert shown["amount"] == "24.00"
            assert "HP-10101" in shown["text"]
            assert asked[-1][0] == "done"

            done = await chat.post(f"/confirmations/{shown['action_id']}", {"confirmed": True})
            receipt = first(done, "receipt")
            assert receipt["reference"].startswith("RF-")
            assert "Actions: submitting the refund…" in [
                d["text"] for e, d in done if e == "tool_activity"
            ]

            view = (await http.get(f"/v1/conversations/{chat.conversation_id}",
                                   headers=chat.auth)).json()  # fmt: skip
            assert view["status"] == "active"
            assert view["confirmation"] is None

    anyio.run(run)
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT amount, status FROM refunds WHERE order_id = 'HP-10101'"
        ).fetchall()
    assert rows == [(Decimal("24.00"), "completed")]


def test_a_stale_card_cannot_be_confirmed(database: TrialDatabase) -> None:
    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, "C-101")
            await chat.post("/messages", {"text": "Please refund the blanket."})
            url = f"/v1/conversations/{chat.conversation_id}/confirmations/ACT-0000000000000000"
            response = await http.post(url, json={"confirmed": True}, headers=chat.auth)
            assert response.status_code == 409

    anyio.run(run)


# --- US3: over the limit, a specialist approves, the receipt reaches the open stream -----------


def test_an_approval_reaches_the_chat_through_the_open_stream(
    database: TrialDatabase, spans: InMemorySpanExporter
) -> None:
    resolved: list[tuple[str, Any]] = []

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, "C-104")
            asked = await chat.post("/messages", {"text": "My lamp arrived broken."})
            shown = first(asked, "confirmation_required")
            waiting = await chat.post(f"/confirmations/{shown['action_id']}", {"confirmed": True})
            pending = first(waiting, "approval_pending")
            approval_id = pending["approval_id"]
            assert pending["expected_wait_minutes"] == 30

            headers = await staff(http)
            queue = (await http.get("/v1/approvals?status=pending", headers=headers)).json()
            assert [item["approval_id"] for item in queue] == [approval_id]
            assert queue[0]["amount"] == "120.00"
            detail = (await http.get(f"/v1/approvals/{approval_id}", headers=headers)).json()
            assert detail["order"]["card_last4"] == "1881"
            contracts = [h["contract"] for h in detail["agent_path"]]
            assert contracts[:2] == ["RouteDecision", "ActionRequest"]
            assert detail["policy_trace"]

            async def watch() -> None:
                url = f"/v1/conversations/{chat.conversation_id}/events"
                response = await http.get(url, headers=chat.auth)  # ends after the outcome
                resolved.extend(events(response.text))

            with anyio.fail_after(60):
                async with anyio.create_task_group() as group:
                    group.start_soon(watch)
                    await anyio.sleep(1)  # the listener is connected
                    decision = {"approved": True, "reason": "Photo on file shows the damage."}
                    response = await http.post(f"/v1/approvals/{approval_id}/decision",
                                           json=decision, headers=headers)  # fmt: skip
                    assert response.status_code == 200, response.text
                    assert response.json()["decided_by"] == "sam"

    anyio.run(run)
    [waited] = [s for s in spans.get_finished_spans() if s.name == "approval.decision"]
    assert waited.attributes is not None
    assert float(str(waited.attributes["relay.approval.wait_seconds"])) >= 0
    resumed = [s for s in spans.get_finished_spans() if s.name == "conversation.turn"
               and s.parent and s.parent.span_id == waited.context.span_id]  # fmt: skip
    assert len(resumed) == 1
    assert first(resolved, "approval_resolved")["approved"] is True
    assert first(resolved, "receipt")["reference"].startswith("RF-")
    with database.connect() as conn:
        refund = conn.execute(
            "SELECT amount, status FROM refunds WHERE order_id = 'HP-48213'"
        ).fetchall()
        decided = conn.execute(
            "SELECT status, decided_by FROM approvals WHERE payload->>'order_id' = 'HP-48213'"
        ).fetchall()
        audit = conn.execute(
            "SELECT actor_id, result_code FROM audit_log WHERE action = 'approval_decision'"
        ).fetchall()
    assert refund == [(Decimal("120.00"), "completed")]
    assert decided == [("used", "sam")]
    assert audit == [("staff:sam", "approved")]


@pytest.mark.parametrize("approved", [True, False])
def test_a_decision_made_before_the_stream_opens_is_replayed(
    database: TrialDatabase, approved: bool
) -> None:
    """The notice is gone by the time the chat listens; the stream replays the saved turn."""
    found: dict[str, Any] = {}

    async def run() -> None:
        async with client(database, demo_scripts) as http:
            chat = await start(http, "C-104")
            asked = await chat.post("/messages", {"text": "My lamp arrived broken."})
            shown = first(asked, "confirmation_required")
            waiting = await chat.post(f"/confirmations/{shown['action_id']}", {"confirmed": True})
            approval_id = first(waiting, "approval_pending")["approval_id"]
            decision = {"approved": approved, "reason": "Checked the photo on file."}
            response = await http.post(f"/v1/approvals/{approval_id}/decision",
                                       json=decision, headers=await staff(http))  # fmt: skip
            assert response.status_code == 200, response.text
            found["reply"] = response.json()["reply"]
            url = f"/v1/conversations/{chat.conversation_id}/events"
            with anyio.fail_after(30):  # before the fix, the stream waited forever
                opened = await http.get(url, params={"approval_id": approval_id},
                                        headers=chat.auth)  # fmt: skip
            found["events"] = events(opened.text)
            bad = await http.get(url, params={"approval_id": "x"}, headers=chat.auth)
            found["bad_status"] = bad.status_code

    anyio.run(run)
    replayed: list[tuple[str, Any]] = found["events"]
    names = [name for name, _ in replayed]
    assert (names[0], names[-1]) == ("approval_resolved", "done")
    assert first(replayed, "approval_resolved")["approved"] is approved
    words = "".join(data["text"] for name, data in replayed if name == "token")
    assert words.strip() == found["reply"]
    assert ("receipt" in names) is approved
    if approved:
        assert first(replayed, "receipt")["reference"].startswith("RF-")
    assert found["bad_status"] == 422


# --- sessions --------------------------------------------------------------------------------


def test_sessions_are_bound_to_their_conversation_and_role(database: TrialDatabase) -> None:
    async def run() -> None:
        async with client(database, demo_scripts) as http:
            mine = await start(http, "C-101")
            other = await start(http, "C-104")
            url = f"/v1/conversations/{other.conversation_id}"
            assert (await http.get(url, headers=mine.auth)).status_code == 404
            assert (await http.post(f"{url}/messages", json={"text": "hi"},
                                    headers=mine.auth)).status_code == 404  # fmt: skip
            assert (await http.get("/v1/approvals", headers=mine.auth)).status_code == 403
            assert (await http.get("/v1/approvals")).status_code == 401
            assert (
                await http.post("/v1/conversations", json={"persona": "C-105"})
            ).status_code == 404
            wrong = {"username": "sam", "password": "nope"}
            assert (await http.post("/v1/staff/session", json=wrong)).status_code == 401
            unknown = {"persona": "C-101", "customer_id": "C-104"}
            assert (await http.post("/v1/conversations", json=unknown)).status_code == 422

    anyio.run(run)


# --- one-time codes ------------------------------------------------------------------------------


def address_script(draft_id: str) -> ScriptedChatModel:
    action: dict[str, Any] = {"action": "update_address", "order_id": "HP-10401", "item_ids": [],
              "amount": None, "reason": "other", "address_draft_id": draft_id}  # fmt: skip
    args = {"order_id": "HP-10401", "address_draft_id": draft_id,
            "idempotency_key": "scripted-address-key-0001"}  # fmt: skip
    script: dict[str, list[dict[str, Any]]] = {
        "router": [
            {
                "text": '{"next": "support", "intent": "change_address",'
                ' "reason": "classified_intent"}'
            }
        ],
        "support": [
            {"tool_calls": [{"name": "get_order", "arguments": {"order_id": "HP-10401"}}]},
            {"output": {"kind": "action", "reply": None, "escalate": None, "request": action}},
        ],
        "actions": [
            {"tool_calls": [{"name": "update_shipping_address", "arguments": args}]},
            {
                "output": {
                    "status": "needs_secure_input",
                    "reference": None,
                    "rule_ids": ["R8"],
                    "reason_code": None,
                }
            },
            {"tool_calls": [{"name": "update_shipping_address", "arguments": args}]},
            {
                "output": {
                    "status": "completed",
                    "reference": None,
                    "rule_ids": ["R8"],
                    "reason_code": None,
                }
            },
        ],
    }
    return ScriptedChatModel(parse_script(script))


CODE = "583920"  # fixed, so the search below can't be fooled by a random match


def test_a_one_time_code_never_reaches_logs_or_checkpoints(
    database: TrialDatabase, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr("relay_support_agents.domain.secure_input.new_code", lambda: CODE)
    seen: dict[str, str] = {}

    async def run() -> None:
        drafts: list[str] = []
        async with client(database, lambda _: address_script(drafts[0])) as http:
            chat = await start(http, "C-104")
            form = {"line1": "9 Cedar Court", "city": "Boulder", "region": "CO",
                    "postal_code": "80304"}  # fmt: skip
            response = await http.post(f"/v1/conversations/{chat.conversation_id}/addresses",
                                       json=form, headers=chat.auth)  # fmt: skip
            assert response.status_code == 200, response.text
            drafts.append(response.json()["address_draft_id"])
            asked = await chat.post(
                "/messages", {"text": "Please ship HP-10401 to my new address."}
            )
            shown = first(asked, "confirmation_required")
            needs = await chat.post(f"/confirmations/{shown['action_id']}", {"confirmed": True})
            request = first(needs, "secure_input_required")
            seen["code"] = request["demo_text_message"]
            url = f"/secure-input/{request['request_id']}"
            wrong = "000000" if seen["code"] != "000000" else "111111"
            bad = await http.post(f"/v1/conversations/{chat.conversation_id}{url}",
                                  json={"code": wrong}, headers=chat.auth)  # fmt: skip
            assert bad.status_code == 400
            done = await chat.post(url, {"code": seen["code"]})
            assert "receipt" in [event for event, _ in done]

    anyio.run(run)
    code = seen["code"]
    assert code == CODE
    assert code not in caplog.text
    for record in caplog.records:
        assert code not in json.dumps(record.__dict__, default=str)
    with database.connect() as conn:
        found = conn.execute(
            "SELECT (SELECT count(*) FROM checkpoint_blobs WHERE position(%s::bytea in blob) > 0)"
            " + (SELECT count(*) FROM checkpoint_writes WHERE position(%s::bytea in blob) > 0)"
            " + (SELECT count(*) FROM checkpoints WHERE checkpoint::text LIKE %s)",
            (code.encode(), code.encode(), f"%{code}%"),
        ).fetchone()
        applied = conn.execute("SELECT status FROM address_drafts").fetchall()
    assert found == (0,)
    assert applied == [("applied",)]
