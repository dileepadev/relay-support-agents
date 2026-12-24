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
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.llm.types import Role
from tests.integration.conftest import DATABASE_URL
from tests.unit.agents.scripted import (
    NOW,
    REQUEST,
    FakePort,
    ScriptedModel,
    StubActions,
    StubSupport,
    agents,
    make_deps,
    ok,
    reply,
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


async def resume_after_restart(
    schema: str, deps: GraphDeps, event: Resume, token: str | None
) -> TurnReply:
    assert DATABASE_URL
    options = f"-csearch_path={schema} -crole={API_ROLE}"
    async with open_checkpointer(DATABASE_URL, options=options) as saver:
        return await Conversation(build_graph(saver), deps).resume(event, token)


def test_a_pending_approval_survives_a_restart_and_resumes(
    conn: psycopg.Connection, seeded: datetime, schema: str
) -> None:
    conn.execute(
        "INSERT INTO conversations (id, customer_id, agent_mode, status)"
        " VALUES ('CV-1', 'C-101', 'multi', 'active')"
    )
    port = FakePort()
    port.replies["request_refund"] = lambda args: (
        ok(refund_id="RF-100002", rule_ids=["R5"])
        if args.get("approval_token") == "approval-token-000000000001"
        else reply("NEEDS_APPROVAL", approval_id="AP-100001", refund_id="RF-100002")
    )
    claim = ActionResult(status=ResultStatus.COMPLETED)
    actions = StubActions(claim)
    model = ScriptedModel({Role.ROUTER: [route("support")]})
    support = StubSupport([SupportOutcome(request=REQUEST)])
    deps = make_deps(model, agents(support, actions=actions), port)
    deps = GraphDeps(**{**deps.__dict__, "record_handoff": api_sink(schema)})

    anyio.run(one_turn, schema, deps, "Please refund my blanket")
    waiting = anyio.run(one_turn, schema, deps, "yes")
    approved = Resume(ResumeKind.APPROVED, "AP-100001")
    done = anyio.run(resume_after_restart, schema, deps, approved, "approval-token-000000000001")

    assert "specialist needs to approve" in waiting.text
    assert done.agents == ("actions",)
    assert done.text == "Done. Your request went through (reference RF-100002)."
    assert actions.tokens == [None, "approval-token-000000000001"]
    keys = {args["idempotency_key"] for _, name, args in port.calls if name == "request_refund"}
    assert len(keys) == 1  # the resumed call reuses the request's key
    assert token_copies(conn, "approval-token-000000000001") == 0  # never checkpointed
    assert token_copies(conn, "AP-100001") > 0  # the search does find stored values


def token_copies(conn: psycopg.Connection, text: str) -> int:
    """How many checkpoint rows hold `text`, in the JSON or the binary blobs."""
    needle = text.encode()
    row = conn.execute(
        "SELECT (SELECT count(*) FROM checkpoints WHERE position(%(t)s in checkpoint::text) > 0)"
        " + (SELECT count(*) FROM checkpoint_blobs WHERE position(%(b)s in blob) > 0)"
        " + (SELECT count(*) FROM checkpoint_writes WHERE position(%(b)s in blob) > 0)",
        {"t": text, "b": needle},
    ).fetchone()
    assert row is not None
    return int(row[0])
