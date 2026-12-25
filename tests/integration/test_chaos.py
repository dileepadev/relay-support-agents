"""Chaos tests (#55, design §19): the MCP server goes away mid-conversation, and the API
restarts while an approval is pending. Both conversations resume.

The MCP server and the API run in process on a trial schema; only the model is scripted.
"""

from dataclasses import dataclass
from typing import Any

import anyio
import httpx2
import yaml

from evals.sandbox import TrialDatabase
from relay_support_agents.agents.mcp_client import McpEndpoint
from relay_support_agents.api.app import UNREACHABLE_TEXT
from relay_support_agents.llm.scripted import ScriptedChatModel, parse_script, script_for
from relay_support_agents.llm.types import LlmRequest, LlmResponse, Role
from tests.integration.test_agent_api import SCRIPTS, client, events, first, staff, start, text_of

# Turn 1 looks an order up; in turn 2 the MCP server dies while Support is thinking.
LOOKUP_SCRIPT = """
router:
  - text: '{"next": "support", "intent": "order_status", "reason": "classified_intent"}'
  - text: '{"next": "support", "intent": "order_status", "reason": "classified_intent"}'
support:
  - tool_calls:
      - {name: get_order, arguments: {order_id: HP-10101}}
  - output:
      {kind: reply, reply: "Your order HP-10101 was delivered.", request: null, escalate: null}
  - tool_calls:
      - {name: get_order, arguments: {order_id: HP-10101}}
"""


@dataclass
class Cable(httpx2.AsyncBaseTransport):
    """The way to the MCP server; `cut` makes every request fail as a stopped task would."""

    inner: httpx2.AsyncBaseTransport
    cut: bool = False

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.cut:
            raise httpx2.ConnectError("connection refused", request=request)
        return await self.inner.handle_async_request(request)


@dataclass
class CutsMidTurn(ScriptedChatModel):
    """Plays the script, and cuts the cable when Support is asked for its `at`-th turn."""

    cable: Cable | None = None
    at: int = 2

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        if role is Role.SUPPORT and self.played.get(role, 0) == self.at and self.cable:
            self.cable.cut = True
        return super().complete(role, request)


def test_the_mcp_server_dies_mid_turn_and_the_conversation_resumes(
    database: TrialDatabase,
) -> None:
    cable = Cable(httpx2.AsyncBaseTransport())
    model = CutsMidTurn(parse_script(yaml.safe_load(LOOKUP_SCRIPT)), cable=cable)

    def reach(endpoint: McpEndpoint) -> McpEndpoint:
        assert endpoint.transport is not None
        cable.inner = endpoint.transport
        return McpEndpoint(endpoint.url, cable)

    seen: dict[str, Any] = {}

    async def run() -> None:
        async with client(database, lambda _: model, reach=reach) as http:
            chat = await start(http, "C-101")
            looked_up = await chat.post("/messages", {"text": "Where is my blanket?"})
            assert "delivered" in text_of(looked_up)

            cut = await chat.post("/messages", {"text": "And can I get a refund for it?"})
            assert cable.cut
            seen["cut"] = cut
            still_down = await chat.post("/handoff")
            seen["still_down"] = still_down

            cable.cut = False  # the task is back, as ECS restarts it
            handed_off = await chat.post("/handoff")
            seen["ticket"] = first(handed_off, "handoff")
            view = await http.get(f"/v1/conversations/{chat.conversation_id}", headers=chat.auth)
            seen["view"] = view.json()

    anyio.run(run)
    assert text_of(seen["cut"]) == UNREACHABLE_TEXT
    assert seen["cut"][-1] == ("done", {"agents": [], "offer_human": True})
    assert not [event for event, _ in seen["cut"] if event == "error"]
    assert text_of(seen["still_down"]) == UNREACHABLE_TEXT  # no ticket while it's down
    assert seen["ticket"]["ticket_id"].startswith("TK-")
    assert seen["view"]["status"] == "escalated"
    lines = [line["text"] for line in seen["view"]["transcript"]]
    assert "Where is my blanket?" in lines  # the first turn survived
    assert any("delivered" in line for line in lines)


def test_the_api_restarts_while_an_approval_is_pending_and_the_approval_resumes_it(
    database: TrialDatabase,
) -> None:
    playing: dict[str, ScriptedChatModel] = {}

    def scripts(customer_id: str) -> ScriptedChatModel:
        """The model, as an outside service: the same answers before and after the restart."""
        return playing.setdefault(customer_id, script_for(SCRIPTS, customer_id))

    seen: dict[str, Any] = {}

    async def first_instance() -> tuple[str, str, dict[str, str]]:
        async with client(database, scripts) as http:
            chat = await start(http, "C-104")
            asked = await chat.post("/messages", {"text": "My lamp arrived broken."})
            card = first(asked, "confirmation_required")
            waiting = await chat.post(f"/confirmations/{card['action_id']}", {"confirmed": True})
            approval = first(waiting, "approval_pending")["approval_id"]
            return chat.conversation_id, approval, chat.auth

    async def second_instance(conversation_id: str, approval: str, auth: dict[str, str]) -> None:
        async with client(database, scripts) as http:
            headers = await staff(http)
            queue = (await http.get("/v1/approvals?status=pending", headers=headers)).json()
            seen["queue"] = [item["approval_id"] for item in queue]

            async def watch() -> None:
                url = f"/v1/conversations/{conversation_id}/events"
                seen["stream"] = events((await http.get(url, headers=auth)).text)

            with anyio.fail_after(60):
                async with anyio.create_task_group() as group:
                    group.start_soon(watch)
                    await anyio.sleep(1)  # the listener is connected
                    decision = {"approved": True, "reason": "Photo on file shows the damage."}
                    response = await http.post(
                        f"/v1/approvals/{approval}/decision", json=decision, headers=headers
                    )
                    seen["decision"] = response.json()
            view = await http.get(f"/v1/conversations/{conversation_id}", headers=auth)
            seen["view"] = view.json()

    async def run() -> None:
        conversation_id, approval, auth = await first_instance()  # then that instance stops
        seen["approval"] = approval
        await second_instance(conversation_id, approval, auth)

    anyio.run(run)
    assert seen["queue"] == [seen["approval"]]
    assert seen["decision"]["approved"] is True
    receipt = first(seen["stream"], "receipt")
    assert receipt["reference"].startswith("RF-")
    assert seen["view"]["status"] == "active"
    assert seen["view"]["pending_approval"] is None
    with database.connect() as conn:
        refunds = conn.execute(
            b"SELECT amount, status FROM refunds WHERE order_id = 'HP-48213'"
        ).fetchall()
    assert [(str(amount), status) for amount, status in refunds] == [("120.00", "completed")]
