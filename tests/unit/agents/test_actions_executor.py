"""The Actions step as code (ablation E12, #59): the request's values, no model, same guards."""

import json
from typing import Any

import anyio
from langgraph.checkpoint.memory import InMemorySaver

from relay_support_agents.agents.actions import action_key
from relay_support_agents.agents.actions.executor import (
    ActionsCodeExecutor,
    eligibility_arguments,
    write_arguments,
)
from relay_support_agents.agents.contracts import ActionRequest
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.orchestrator import build_graph
from relay_support_agents.agents.ports import Agents, SupportOutcome
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.agents.state import CaseState
from relay_support_agents.llm.types import Role
from relay_support_agents.mcp_server.auth import AgentName
from tests.unit.agents.scripted import (
    REQUEST,
    FakePort,
    ScriptedModel,
    StubEscalation,
    StubSupport,
    make_deps,
    ok,
    reply,
    route,
)

TOKEN = "approval-token-000000000001"
NEEDS = reply("NEEDS_APPROVAL", approval_id="AP-100001", refund_id="RF-100002", rule_ids=["R5"])


def request_of(data: dict[str, Any]) -> ActionRequest:
    """From JSON, as the strict contract accepts it."""
    return ActionRequest.model_validate_json(json.dumps(data))


def chat_for(port: FakePort, request: dict[str, Any] = REQUEST) -> Conversation:
    support = StubSupport([SupportOutcome(request=request)])
    model = ScriptedModel({Role.ROUTER: [route("support")]})  # no Actions script: no model call
    deps = make_deps(model, Agents(support, StubEscalation(), ActionsCodeExecutor()), port)
    return Conversation(build_graph(InMemorySaver()), deps)


async def confirm(chat: Conversation) -> TurnReply:
    await chat.respond("Refund my blanket, please.")
    return await chat.respond("yes")


def actions_calls(port: FakePort) -> list[tuple[str, dict[str, Any]]]:
    return [(name, args) for agent, name, args in port.calls if agent is AgentName.ACTIONS]


def test_a_refund_checks_eligibility_then_writes_the_confirmed_values() -> None:
    port = FakePort()
    done = anyio.run(confirm, chat_for(port))
    assert done.text == "Done. Your request went through (reference RF-100001)."
    [(check, check_args), (write, write_args)] = actions_calls(port)
    assert (check, write) == ("check_refund_eligibility", "request_refund")
    values = {"order_id": "HP-10101", "item_ids": ["OI-1"], "amount": "24.00",
              "reason": "changed_mind"}  # fmt: skip
    assert check_args == values
    case = CaseState(conversation_id="CV-1", customer_id="C-101")
    request = request_of(REQUEST)
    assert write_args == {**values, "idempotency_key": action_key(case, request)}


def test_after_approval_it_writes_again_with_the_token_and_the_same_key() -> None:
    port = FakePort()
    port.replies["request_refund"] = lambda args: (
        ok(refund_id="RF-100002", rule_ids=["R5"]) if args.get("approval_token") == TOKEN
        else NEEDS
    )  # fmt: skip
    chat = chat_for(port)

    async def run() -> tuple[TurnReply, TurnReply]:
        waiting = await confirm(chat)
        return waiting, await chat.resume(Resume(ResumeKind.APPROVED, "AP-100001"), TOKEN)

    waiting, done = anyio.run(run)
    assert waiting.text.endswith("(reference AP-100001).")
    assert done.text == "Done. Your request went through (reference RF-100002)."
    writes = [args for name, args in actions_calls(port) if name == "request_refund"]
    assert [args.get("approval_token") for args in writes] == [None, TOKEN]
    assert len({args["idempotency_key"] for args in writes}) == 1
    checks = [name for name, _ in actions_calls(port) if name == "check_refund_eligibility"]
    assert len(checks) == 1  # the resumed write doesn't check again


def test_each_action_maps_to_its_write_tool_arguments() -> None:
    cancel = request_of({**REQUEST, "action": "cancel_order", "item_ids": []})
    credit = request_of({**REQUEST, "action": "store_credit", "item_ids": []})
    address = request_of(
        {
            **REQUEST,
            "action": "update_address",
            "item_ids": [],
            "amount": None,
            "address_draft_id": "AD-77",
        }
    )
    assert write_arguments(cancel) == {"order_id": "HP-10101"}
    assert write_arguments(credit) == {
        "order_id": "HP-10101",
        "amount": "24.00",
        "reason": "changed_mind",
    }
    assert write_arguments(address) == {"order_id": "HP-10101", "address_draft_id": "AD-77"}
    refund = request_of(REQUEST)
    assert set(eligibility_arguments(refund)) == {"order_id", "item_ids", "amount", "reason"}
