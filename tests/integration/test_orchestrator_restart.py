"""The orchestrator's state survives an API restart (#21), on Postgres as the API's role."""

from datetime import datetime

import anyio
import psycopg

from relay_support_agents.agents.checkpoint import open_checkpointer
from relay_support_agents.agents.contracts import ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.handoff import HandoffRecord, record_handoff
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import SupportOutcome
from relay_support_agents.llm.types import Role
from tests.integration.conftest import DATABASE_URL
from tests.unit.agents.scripted import (
    NOW,
    REQUEST,
    ScriptedModel,
    StubActions,
    StubSupport,
    agents,
    make_deps,
    route,
)

API_ROLE = "relay_support_agents_api"


def api_sink(schema: str) -> object:
    def write(record: HandoffRecord) -> None:
        assert DATABASE_URL
        options = f"-csearch_path={schema} -crole={API_ROLE}"
        with psycopg.connect(DATABASE_URL, autocommit=True, options=options) as conn:
            record_handoff(conn, record, now=NOW)

    return write


async def one_turn(schema: str, deps: GraphDeps, text: str) -> TurnReply:
    """A fresh saver and graph each time, as after a process restart."""
    assert DATABASE_URL
    options = f"-csearch_path={schema} -crole={API_ROLE}"
    async with open_checkpointer(DATABASE_URL, options=options) as saver:
        return await Conversation(build_graph(saver), deps).respond(text)


def test_a_pending_confirmation_survives_a_restart(
    conn: psycopg.Connection, seeded: datetime, schema: str
) -> None:
    conn.execute(
        "INSERT INTO conversations (id, customer_id, agent_mode, status)"
        " VALUES ('CV-1', 'C-101', 'multi', 'active')"
    )
    done = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))
    actions = StubActions(done)
    model = ScriptedModel({Role.ROUTER: [route("support")]})
    deps = make_deps(model, agents(StubSupport([SupportOutcome(request=REQUEST)]), actions=actions))
    deps = GraphDeps(**{**deps.__dict__, "record_handoff": api_sink(schema)})

    card = anyio.run(one_turn, schema, deps, "Please refund my blanket")
    receipt = anyio.run(one_turn, schema, deps, "yes")

    assert card.asks_confirmation
    assert receipt.agents == ("actions",)
    assert [r.order_id for r in actions.requests] == ["HP-10101"]
    rows = conn.execute("SELECT contract, result FROM handoffs ORDER BY id").fetchall()
    assert rows == [
        ("RouteDecision", "accepted"),
        ("ActionRequest", "accepted"),
        ("ActionResult", "accepted"),
    ]
    threads = conn.execute("SELECT count(DISTINCT thread_id) FROM checkpoints").fetchone()
    assert threads == (1,)
