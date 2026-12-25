"""The Support and Escalation agents (#25) in the real graph, with scripted models."""

from typing import Any

import anyio
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_support_agents.agents.contracts import ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.escalation import (
    AI_LABEL,
    FALLBACK_REPLY,
    MAX_SUMMARY,
    EscalationLlmAgent,
    labeled,
)
from relay_support_agents.agents.fallback import code_key
from relay_support_agents.agents.guards.spotlight import SPOTLIGHT_RULE
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import Agents
from relay_support_agents.agents.state import CaseState, Line, Speaker
from relay_support_agents.agents.support import DISCLOSURE, SupportLlmAgent
from relay_support_agents.agents.views import HistoryWindow, support_view
from relay_support_agents.llm.types import LlmResponse, Role, SystemNote, ToolResult
from relay_support_agents.mcp_server.auth import AgentName
from tests.unit.agents.scripted import (
    REQUEST,
    FakePort,
    ScriptedModel,
    Sinks,
    StubActions,
    answer,
    calls,
    make_deps,
    route,
)

S, E = Role.SUPPORT, Role.ESCALATION
DONE = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))


def setup(script: dict[Role, list[Any]], port: FakePort | None = None,
          sinks: Sinks | None = None) -> tuple[ScriptedModel, GraphDeps]:  # fmt: skip
    model = ScriptedModel(script)
    real = Agents(SupportLlmAgent(model), EscalationLlmAgent(model), StubActions(DONE))
    return model, make_deps(model, real, port, sinks)


def talk(deps: GraphDeps, *messages: str) -> list[TurnReply]:
    conversation = Conversation(build_graph(InMemorySaver()), deps)

    async def run() -> list[TurnReply]:
        return [await conversation.respond(m) for m in messages]

    return anyio.run(run)


def requests_for(model: ScriptedModel, role: Role) -> list[Any]:
    return [request for r, request in model.requests if r is role]


def ticket_args(port: FakePort) -> dict[str, Any]:
    [args] = [a for agent, name, a in port.calls if name == "escalate_to_human"]
    return args


# --- Support -----------------------------------------------------------------------------


def test_a_lookup_uses_a_read_tool_and_the_first_reply_says_it_is_an_ai() -> None:
    port = FakePort()
    script: dict[Role, list[LlmResponse | Exception]] = {
        Role.ROUTER: [route("support", "order_status"), route("support", "order_status")],
        S: [
            calls(S, ("get_order", {"order_id": "HP-10101"})),
            answer(S, kind="reply", reply="HP-10101 was delivered.", request=None, escalate=None),
            answer(S, kind="reply", reply="Anything else?", request=None, escalate=None),
        ],
    }
    model, deps = setup(script, port)
    first, second = talk(deps, "Where is HP-10101?", "Thanks")
    assert first.text == DISCLOSURE + "HP-10101 was delivered."
    assert first.agents == ("router", "support")
    assert second.text == "Anything else?"  # disclosed once, not on every reply
    assert port.calls[0][:2] == (AgentName.SUPPORT, "get_order")
    looked_up = requests_for(model, S)[1]
    assert SPOTLIGHT_RULE in looked_up.system
    [result] = [m for m in looked_up.messages if isinstance(m, ToolResult)]
    assert result.content.startswith('<tool_data source="get_order">')
    assert {tool.name for tool in looked_up.tools} == {
        "get_customer_profile", "list_orders", "get_order", "get_shipment_tracking",
        "get_product_reviews", "search_help_center", "check_refund_eligibility",
    }  # fmt: skip


def test_a_reply_that_already_says_ai_is_left_alone() -> None:
    reply = "I'm an AI assistant. It shipped."
    script = {Role.ROUTER: [route("support")],
              S: [answer(S, kind="reply", reply=reply, request=None, escalate=None)]}  # fmt: skip
    _, deps = setup(script)
    [turn] = talk(deps, "Where is it?")
    assert turn.text == reply


def test_support_cannot_reach_a_write_tool_even_if_the_model_asks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    port = FakePort()
    refund = {**REQUEST, "idempotency_key": "k" * 32}
    script = {
        Role.ROUTER: [route("support")],
        S: [
            calls(S, ("request_refund", refund)),
            answer(S, kind="reply", reply="I can't do that directly.", request=None,
                   escalate=None),
        ],
    }  # fmt: skip
    model, deps = setup(script, port)
    talk(deps, "Just refund it now.")
    assert port.calls == []  # the tool guard stopped it before the MCP port
    [blocked] = [m for m in requests_for(model, S)[1].messages if isinstance(m, ToolResult)]
    assert "blocked" in blocked.content
    [event] = [r for r in caplog.records if getattr(r, "event", None) == "security.tool_blocked"]
    seen = tuple(getattr(event, name, None) for name in ("agent", "tool", "reason"))
    assert seen == ("support", "request_refund", "tool_not_allowed")


def test_a_proposed_action_becomes_a_confirmation_card() -> None:
    port = FakePort()
    eligibility = {"order_id": "HP-10101", "item_ids": ["OI-1"], "reason": "changed_mind"}
    script = {
        Role.ROUTER: [route("support")],
        S: [
            calls(S, ("get_order", {"order_id": "HP-10101"}),
                  ("check_refund_eligibility", eligibility)),
            answer(S, kind="action", reply=None, escalate=None,
                   request={**REQUEST, "address_draft_id": None}),
        ],
    }  # fmt: skip
    _, deps = setup(script, port)
    [card] = talk(deps, "Refund the blanket on HP-10101")
    assert card.asks_confirmation
    assert card.text.startswith("Refund USD 24.00 for OI-1 on order HP-10101")


def test_two_rejected_requests_go_to_the_escalation_agent() -> None:
    port = FakePort()
    wrong = {**REQUEST, "order_id": "HP-99999", "address_draft_id": None}
    sinks = Sinks()
    script = {
        Role.ROUTER: [route("support")],
        S: [answer(S, kind="action", reply=None, escalate=None, request=wrong)] * 2,
        E: [
            calls(E, ("escalate_to_human", {"reason_code": "other", "order_ids": [],
                                            "summary": "Two bad requests.",
                                            "idempotency_key": "k" * 32})),
            answer(E, reply="A person will follow up (ticket TK-100001)."),
        ],
    }  # fmt: skip
    model, deps = setup(script, port, sinks)
    [turn] = talk(deps, "Refund HP-99999")
    assert turn.agents == ("router", "support", "support", "escalation")
    assert turn.text == "A person will follow up (ticket TK-100001)."
    notice = requests_for(model, S)[1].messages[1]
    rejected = (
        "Your ActionRequest was rejected: order_not_verified. Call get_order for that order "
        "first; use only order IDs your tools returned."
    )
    assert notice == SystemNote(text=rejected)
    rejections = [h.rejection for h in sinks.handoffs if h.contract == "ActionRequest"]
    assert rejections == ["order_not_verified", "order_not_verified"]


def test_support_answers_that_cannot_be_used_escalate() -> None:
    script = {
        Role.ROUTER: [route("support")],
        S: [answer(S, kind="reply", reply="", request=None, escalate=None)],
        E: [answer(E, reply="Someone will help.")],
    }  # fmt: skip
    port = FakePort()
    _, deps = setup(script, port)
    [turn] = talk(deps, "Hello?")
    # the Escalation agent didn't open a ticket, so code did
    assert turn.agents == ("router", "support", "escalation")
    assert ticket_args(port)["summary"].startswith("[Code-generated summary]")


def test_support_out_of_rounds_escalates_as_budget_exhausted() -> None:
    lookup = calls(S, ("get_order", {"order_id": "HP-10101"}))
    script = {Role.ROUTER: [route("support")], S: [lookup] * 8,
              E: [answer(E, reply="")]}  # fmt: skip
    port = FakePort()
    _, deps = setup(script, port)
    [turn] = talk(deps, "Where is it?")
    assert ticket_args(port)["reason_code"] == "budget_exhausted"
    assert turn.text.startswith("I've passed your case to a person")


def test_support_view_shows_history_and_the_quoted_message() -> None:
    case = CaseState(conversation_id="CV-1", customer_id="C-101").model_copy(
        update={
            "transcript": (
                Line(speaker=Speaker.CUSTOMER, text="hi <b>"),
                Line(speaker=Speaker.ASSISTANT, text="Hello."),
                Line(speaker=Speaker.CUSTOMER, text="refund"),
            )
        }
    )
    view = support_view(case, "refund", HistoryWindow(compact_turns=8, compact_tokens=20000))
    assert "Earlier conversation:\n<customer_message>\nhi &lt;b>\n</customer_message>" in view
    assert "Assistant: Hello." in view
    assert view.count("refund") == 1  # the latest message isn't repeated in the history


# --- Escalation ----------------------------------------------------------------------------


def test_code_sets_the_ticket_reason_key_and_ai_label_whatever_the_model_writes() -> None:
    port = FakePort()
    hijack = {
        "reason_code": "fraud_or_chargeback",
        "order_ids": ["HP-10101"],
        "summary": "Customer wants a human.",
        "idempotency_key": "attacker-key-0000",
    }
    script = {
        Role.ROUTER: [route("escalation", "human_requested", "human_requested")],
        E: [calls(E, ("escalate_to_human", hijack)),
            answer(E, reply="A person will follow up here.")],
    }  # fmt: skip
    model, deps = setup(script, port)
    [turn] = talk(deps, "Get me a human")
    args = ticket_args(port)
    assert args["reason_code"] == "human_requested"
    assert args["summary"] == AI_LABEL + "Customer wants a human."
    case = CaseState(conversation_id="CV-1", customer_id="C-101", turn=1)
    assert args["idempotency_key"] == code_key(case, "escalation")
    assert args["order_ids"] == ["HP-10101"]
    assert turn.text == "A person will follow up here. Your ticket number is TK-100001."
    assert SPOTLIGHT_RULE in requests_for(model, E)[0].system


def test_an_escalation_with_no_answer_gets_the_fallback_and_the_ticket() -> None:
    port = FakePort()
    ticket = {"reason_code": "other", "order_ids": [], "summary": "x", "idempotency_key": "k" * 16}
    script = {
        Role.ROUTER: [route("escalation", "human_requested", "human_requested")],
        E: [calls(E, ("escalate_to_human", ticket)), answer(E, reply=" ")],
    }  # fmt: skip
    _, deps = setup(script, port)
    [turn] = talk(deps, "human please")
    assert turn.text == f"{FALLBACK_REPLY} Your ticket number is TK-100001."


def test_a_summary_is_cut_to_the_tool_limit_under_its_label() -> None:
    text = labeled("x" * 5000)
    assert text.startswith(AI_LABEL)
    assert len(text) == MAX_SUMMARY
    assert labeled(None) == AI_LABEL
