"""Context engineering (#40): stable prefixes, notices, compaction, policy lookups, usage."""

import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anyio
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_support_agents.agents.contracts import ActionRequest, ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.metering import RoleUsage, UsageMeter, merge
from relay_support_agents.agents.notices import WRITES_OFF, operator_notices
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import Agents
from relay_support_agents.agents.state import (
    CaseState,
    EligibilityFact,
    Line,
    PendingAction,
    Speaker,
    VerifiedOrder,
)
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.agents.views import (
    HistoryWindow,
    escalation_view,
    history,
    needs_compaction,
    support_view,
)
from relay_support_agents.config import Settings
from relay_support_agents.llm.types import (
    LlmRequest,
    LlmResponse,
    Role,
    SystemNote,
    Usage,
    UserText,
)
from tests.unit.agents.scripted import (
    ScriptedModel,
    StubActions,
    answer,
    make_deps,
    route,
)

S = Role.SUPPORT
WINDOW = HistoryWindow(compact_turns=8, compact_tokens=20000)
PROMPTS = Path(__file__).parents[3] / "src" / "relay_support_agents" / "agents"
REPLY: dict[str, Any] = {"kind": "reply", "request": None, "escalate": None}
DONE = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))


def support_script(*replies: str) -> dict[Role, list[LlmResponse | Exception]]:
    return {
        Role.ROUTER: [route("support", "order_status") for _ in replies],
        S: [answer(S, reply=text, **REPLY) for text in replies],
    }


def build(model: ScriptedModel, **changes: Any) -> GraphDeps:
    agents = Agents(SupportLlmAgent(model), EscalationLlmAgent(model), StubActions(DONE))
    return replace(make_deps(model, agents), **changes)


def talk(deps: GraphDeps, *messages: str, meter: UsageMeter | None = None) -> list[TurnReply]:
    conversation = Conversation(build_graph(InMemorySaver()), deps, meter)

    async def run() -> list[TurnReply]:
        return [await conversation.respond(m) for m in messages]

    return anyio.run(run)


def support_requests(model: ScriptedModel) -> list[LlmRequest]:
    return [request for role, request in model.requests if role is S]


# --- A stable prefix per agent -------------------------------------------------------------


def test_the_cached_prefix_is_byte_identical_across_conversations() -> None:
    first = ScriptedModel(support_script("HP-10101 was delivered."))
    second = ScriptedModel(support_script("It's on its way."))
    talk(build(first), "Where is HP-10101?")
    talk(build(second, conversation_id="CV-2", customer_id="C-202"), "Where is my lamp?")
    for role in (Role.ROUTER, S):
        [a] = [r for got, r in first.requests if got is role]
        [b] = [r for got, r in second.requests if got is role]
        assert a.cache_prefix
        assert b.cache_prefix
        assert a.system == b.system
        assert [t.model_dump_json() for t in a.tools] == [t.model_dump_json() for t in b.tools]
        assert a.messages != b.messages  # only the messages change
        for volatile in ("CV-1", "CV-2", "C-101", "C-202", "2026"):
            assert volatile not in a.system


# --- Operator notices ------------------------------------------------------------------------


def test_operator_notices_go_as_system_notes_after_the_view_not_into_the_prompt() -> None:
    model = ScriptedModel(support_script("I can't change orders right now."))
    talk(build(model, operator_notices=(WRITES_OFF,)), "Refund HP-10101 please")
    [request] = support_requests(model)
    view, note = request.messages
    assert isinstance(view, UserText)
    assert note == SystemNote(text=WRITES_OFF)
    assert WRITES_OFF not in request.system
    assert WRITES_OFF not in view.text


def test_without_switches_there_are_no_notes() -> None:
    model = ScriptedModel(support_script("Delivered."))
    talk(build(model), "Where is HP-10101?")
    [request] = support_requests(model)
    assert not any(isinstance(m, SystemNote) for m in request.messages)


def test_the_write_switch_makes_the_notice() -> None:
    def settings(enabled: bool) -> Settings:
        return cast(Settings, SimpleNamespace(write_tools_enabled=enabled))

    assert operator_notices(settings(True)) == ()
    assert operator_notices(settings(False)) == (WRITES_OFF,)


def test_a_system_note_must_sit_where_the_messages_api_takes_it() -> None:
    def request(*messages: UserText | SystemNote) -> LlmRequest:
        return LlmRequest(system="s", messages=messages, max_tokens=10)

    request(UserText(text="hi"), SystemNote(text="note"))
    with pytest.raises(ValueError, match="must follow"):
        request(SystemNote(text="note"), UserText(text="hi"))
    with pytest.raises(ValueError, match="must come before"):
        request(UserText(text="a"), SystemNote(text="note"), UserText(text="b"))


# --- Compaction --------------------------------------------------------------------------------


def long_case(turns: int) -> CaseState:
    lines: list[Line] = []
    for i in range(turns):
        lines.append(Line(speaker=Speaker.CUSTOMER, text=f"message {i}"))
        lines.append(Line(speaker=Speaker.ASSISTANT, text=f"answer {i}"))
    request = ActionRequest.model_validate_json(
        '{"action": "refund", "order_id": "HP-10101", "item_ids": ["OI-1"], '
        '"amount": "24.00", "reason": "changed_mind"}'
    )
    return CaseState(conversation_id="CV-1", customer_id="C-101").model_copy(
        update={
            "transcript": (*lines, Line(speaker=Speaker.CUSTOMER, text="latest")),
            "verified_orders": {
                "HP-10101": VerifiedOrder(
                    order_id="HP-10101", status="delivered", item_ids=frozenset({"OI-1"})
                )
            },
            "eligibility": EligibilityFact(
                order_id="HP-10101", item_ids=frozenset({"OI-1"}), refundable=Decimal("24.00")
            ),
            "pending_action": PendingAction(request=request, confirmed=True),
            "ticket_id": "TK-100001",
            "events": ("Refund RF-100001 completed for HP-10101.",),
        }
    )


def test_a_short_conversation_is_shown_in_full() -> None:
    case = long_case(3)
    shown = history(case, WINDOW)
    assert "left out" not in shown
    assert all(f"message {i}" in shown for i in range(3))
    assert "latest" not in shown  # the latest message has its own section


def test_past_eight_customer_turns_older_lines_are_left_out_but_the_facts_stay() -> None:
    case = long_case(12)
    view = support_view(case, "latest", WINDOW)
    assert "(18 earlier messages left out; the case summary above has their facts.)" in view
    assert "message 0" not in view
    assert "message 11" in view
    assert "answer 11" in view
    for fact in (
        "Order HP-10101: delivered; items OI-1.",
        "Latest eligibility check: HP-10101 (OI-1), refundable 24.00.",
        "Held action: refund on HP-10101, items OI-1, USD 24.00, reason changed_mind "
        "(confirmed by the customer).",
        "Ticket: TK-100001.",
        "Refund RF-100001 completed for HP-10101.",
    ):
        assert fact in view
    assert len(case.transcript) == 25  # the full transcript stays in the state for audit
    assert "Ticket: TK-100001." in escalation_view(case, "latest", "customer_request", WINDOW)


def test_the_token_estimate_also_triggers_compaction() -> None:
    lines = (Line(speaker=Speaker.CUSTOMER, text="x" * 400),)
    assert not needs_compaction(lines, WINDOW)
    assert needs_compaction(lines, HistoryWindow(compact_turns=8, compact_tokens=50))


# --- Just-in-time policy -----------------------------------------------------------------------


@pytest.mark.parametrize("agent", ["support", "single"])
def test_prompts_look_policy_up_instead_of_holding_it(agent: str) -> None:
    prompt = (PROMPTS / agent / "prompt.txt").read_text(encoding="utf-8")
    assert "search_help_center" in prompt
    assert not re.search(r"\$\s*\d|\d+\s*(days?|%|percent)", prompt)


# --- Usage per agent -----------------------------------------------------------------------------


def used(prompt: int, cached: int, output: int) -> Usage:
    return Usage(input_tokens=prompt - cached, cache_read_tokens=cached, output_tokens=output)


def test_the_meter_counts_per_role_and_starts_again_after_take() -> None:
    model = ScriptedModel(support_script("Delivered."))
    meter = UsageMeter(model)
    request = LlmRequest(system="s", messages=(UserText(text="hi"),), max_tokens=10)
    meter.complete(Role.ROUTER, request)
    meter.complete(S, request)
    taken = meter.take()
    assert set(taken) == {"router", "support"}
    assert taken["router"] == RoleUsage(
        calls=1, prompt_tokens=10, output_tokens=5, cost_usd=Decimal("0.001")
    )
    assert meter.take() == {}


def test_cache_hit_rate_is_cache_reads_over_prompt_tokens() -> None:
    usage = RoleUsage().add(used(1000, 900, 50)).add(used(1000, 700, 50))
    assert usage.calls == 2
    assert usage.cache_hit_rate == pytest.approx(0.8)
    assert RoleUsage().cache_hit_rate == 0.0
    total = merge({"support": usage}, {"support": usage, "router": RoleUsage(1, 10, 0, 2)})
    assert total["support"].calls == 4
    assert total["router"].prompt_tokens == 10


def test_each_turn_reports_its_usage_per_agent(caplog: pytest.LogCaptureFixture) -> None:
    model = ScriptedModel(support_script("Delivered.", "Anything else?"))
    meter = UsageMeter(model)
    agents = Agents(SupportLlmAgent(meter), EscalationLlmAgent(meter), StubActions(DONE))
    deps = replace(make_deps(model, agents), model=meter)
    caplog.set_level("INFO")
    first, second = talk(deps, "Where is HP-10101?", "Thanks", meter=meter)
    assert set(first.usage) == {"router", "support"}
    assert first.usage["support"].calls == 1
    assert second.usage["router"].calls == 1  # each turn counts only its own calls
    events = [r for r in caplog.records if getattr(r, "event", "") == "turn.usage"]
    assert {getattr(r, "role", "") for r in events} == {"router", "support"}
    assert len(events) == 4


def test_without_a_meter_a_turn_has_no_usage() -> None:
    model = ScriptedModel(support_script("Delivered."))
    [reply] = talk(build(model), "Where is HP-10101?")
    assert reply.usage == {}
