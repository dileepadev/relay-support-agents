"""E5 (#58): the plain loop runs the orchestrator's nodes exactly as the LangGraph graph does."""

from typing import Any

import anyio
import pytest
from langgraph.checkpoint.memory import InMemorySaver

import evals.plain_loop as plain
from evals.plain_loop import MAX_STEPS, PlainLoop
from relay_support_agents.agents.contracts import ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation
from relay_support_agents.agents.orchestrator import build_graph
from relay_support_agents.agents.ports import SupportOutcome
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.llm.types import Role
from tests.unit.agents.scripted import (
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

TOKEN = "approval-token-000000000001"
NEEDS = reply("NEEDS_APPROVAL", approval_id="AP-100001", refund_id="RF-100002", rule_ids=["R5"])


def approval_port() -> FakePort:
    port = FakePort()
    port.replies["request_refund"] = lambda args: (
        ok(refund_id="RF-100002", rule_ids=["R5"]) if args.get("approval_token") == TOKEN
        else NEEDS
    )  # fmt: skip
    return port


def chat_with(graph: Any, port: FakePort) -> Conversation:
    support = StubSupport(
        [SupportOutcome(request=REQUEST), SupportOutcome(reply="Still with the specialist.")]
    )
    model = ScriptedModel({Role.ROUTER: [route("support"), route("support")]})
    actions = StubActions(ActionResult(status=ResultStatus.COMPLETED))
    return Conversation(graph, make_deps(model, agents(support, actions=actions), port))


async def conversation(chat: Conversation) -> list[str]:
    """A refund that needs approval, a question while it waits, the approval, a hand-off."""
    texts = [(await chat.respond("Refund my blanket, please.")).text]
    texts.append((await chat.respond("yes")).text)
    texts.append((await chat.respond("Any news?")).text)
    texts.append((await chat.resume(Resume(ResumeKind.APPROVED, "AP-100001"), TOKEN)).text)
    texts.append((await chat.hand_off()).text)
    case = await chat.case()
    assert case is not None
    texts.append(f"{len(case.transcript)} lines, ticket {case.ticket_id}")
    return texts


def run_with(graph: Any) -> tuple[list[str], list[tuple[Any, str, dict[str, Any]]]]:
    port = approval_port()
    texts = anyio.run(conversation, chat_with(graph, port))
    return texts, port.calls


def test_the_plain_loop_gives_the_same_replies_and_tool_calls_as_langgraph() -> None:
    graph_texts, graph_calls = run_with(build_graph(InMemorySaver()))
    plain_texts, plain_calls = run_with(PlainLoop())
    assert plain_texts == graph_texts
    assert plain_calls == graph_calls
    assert plain_texts[3] == "Done. Your request went through (reference RF-100002)."


def test_a_node_that_never_finishes_fails_instead_of_spinning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def spin(state: dict[str, Any], runtime: Any) -> dict[str, Any]:
        return {"next": "intake"}

    steps: dict[str, Any] = plain.STEPS
    monkeypatch.setitem(steps, "intake", spin)
    config: Any = {"configurable": {"thread_id": "CV-1"}}
    context: Any = None

    async def run() -> None:
        await PlainLoop().ainvoke({"message": "hi"}, config, context=context)

    with pytest.raises(RuntimeError, match=f"no finish after {MAX_STEPS} steps"):
        anyio.run(run)
