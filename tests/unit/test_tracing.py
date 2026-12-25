"""Tracing (#44): one trace per turn with agent, handoff, guard, tool and model spans, redacted."""

import json
import logging
import secrets
from dataclasses import replace
from decimal import Decimal
from typing import Any

import anyio
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

from relay_support_agents.agents.contracts import ActionResult, ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import Agents
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.config import Settings
from relay_support_agents.llm.anthropic_adapter import AnthropicAdapter
from relay_support_agents.llm.client import Backend, LlmClient, RoleModels
from relay_support_agents.llm.types import JsonObject, Provider, Role
from relay_support_agents.observability.logging import JsonFormatter
from relay_support_agents.observability.tracing import (
    configure_tracing,
    langfuse_headers,
    otlp_exporter,
    tracer,
)
from tests.unit.agents.scripted import (
    REQUEST,
    FakePort,
    ScriptedModel,
    StubActions,
    answer,
    calls,
    make_deps,
    ok,
    reply,
    route,
)
from tests.unit.llm.samples import REQUEST as LLM_REQUEST
from tests.unit.llm.samples import anthropic_message
from tests.unit.llm.test_client import PRICES

S = Role.SUPPORT
EMAIL, PHONE, CODE = "dana.reyes@example.com", "(555) 010-4477", "482913"
APPROVAL_TOKEN = secrets.token_urlsafe(32)
ELIGIBILITY = {"order_id": "HP-10101", "item_ids": ["OI-1"], "reason": "changed_mind"}
CLAIM = ActionResult(status=ResultStatus.COMPLETED, reference="RF-100001", rule_ids=("R4",))


def refund_script() -> dict[Role, list[Any]]:
    return {
        Role.ROUTER: [route("support")],
        S: [
            calls(S, ("get_customer_profile", {}), ("get_order", {"order_id": "HP-10101"}),
                  ("check_refund_eligibility", ELIGIBILITY)),
            answer(S, kind="action", reply=None, escalate=None,
                   request={**REQUEST, "address_draft_id": None}),
        ],
    }  # fmt: skip


def conversation(port: FakePort) -> tuple[Conversation, GraphDeps]:
    port.replies.setdefault("get_customer_profile", ok(customer_id="C-101"))
    meter = UsageMeter(ScriptedModel(refund_script()))
    real = Agents(SupportLlmAgent(meter), EscalationLlmAgent(meter), StubActions(CLAIM))
    deps = replace(make_deps(ScriptedModel({}), real, port), model=meter)
    return Conversation(build_graph(InMemorySaver()), deps, meter), deps


def by_name(spans: tuple[ReadableSpan, ...], name: str) -> ReadableSpan:
    [found] = [s for s in spans if s.name == name]
    return found


def children(spans: tuple[ReadableSpan, ...], parent: ReadableSpan) -> list[str]:
    return [s.name for s in spans if s.parent and s.parent.span_id == parent.context.span_id]


def test_a_turn_is_one_trace_with_agent_handoff_guard_and_tool_spans(
    spans: InMemorySpanExporter,
) -> None:
    talking, _ = conversation(FakePort())
    card = anyio.run(talking.respond, "Refund the blanket on HP-10101")
    assert card.asks_confirmation
    finished = spans.get_finished_spans()
    root = by_name(finished, "conversation.turn")
    assert root.parent is None
    assert {s.context.trace_id for s in finished} == {root.context.trace_id}
    assert root.attributes is not None
    assert root.attributes["langfuse.session.id"] == "CV-1"
    assert root.attributes["relay.agents"] == ("router", "support")
    assert root.attributes["relay.cost_by_agent.support"] == pytest.approx(0.003)
    assert root.attributes["relay.cost_by_agent.router"] == pytest.approx(0.001)
    assert root.attributes["relay.budget.tool_calls"] == 3
    assert children(finished, root) == [
        "node intake", "invoke_agent router", "invoke_agent support", "node handoff", "node finish",
    ]  # fmt: skip
    support = by_name(finished, "invoke_agent support")
    assert children(finished, support) == [
        "execute_tool get_customer_profile", "execute_tool get_order",
        "execute_tool check_refund_eligibility",
    ]  # fmt: skip
    router = by_name(finished, "invoke_agent router")
    assert children(finished, router) == ["handoff router -> support"]
    handoff = by_name(finished, "handoff support -> code")
    assert handoff.attributes is not None
    assert handoff.attributes["relay.handoff.result"] == "accepted"
    assert json.loads(str(handoff.attributes["relay.handoff.payload"]))["order_id"] == "HP-10101"
    tool = by_name(finished, "execute_tool get_order")
    assert tool.attributes is not None
    assert tool.attributes["langfuse.observation.type"] == "tool"
    assert tool.attributes["relay.tool.result_code"] == "OK"
    assert tool.attributes["relay.tool.argument_names"] == ("order_id",)
    types = {s.name: (s.attributes or {}).get("langfuse.observation.type") for s in finished}
    assert types["guard input"] == types["guard handoff"] == "guardrail"
    assert types["invoke_agent support"] == "agent"


def approval_port() -> FakePort:
    """The refund first waits for a specialist, then goes through with the token."""
    port = FakePort()
    port.replies["get_customer_profile"] = ok(customer_id="C-101", email=EMAIL, phone=PHONE)
    answers = iter([
        reply("NEEDS_APPROVAL", approval_id="AP-100001", refund_id="RF-100002", rule_ids=["R5"]),
        ok(refund_id="RF-100002", rule_ids=["R5"]),
    ])  # fmt: skip
    port.replies["request_refund"] = lambda _args: next(answers)
    return port


def test_the_exported_conversation_holds_no_personal_data_or_secrets(
    spans: InMemorySpanExporter,
) -> None:
    port = approval_port()
    talking, _ = conversation(port)
    message = f"I'm {EMAIL}, phone {PHONE}, my code is {CODE}. Refund the blanket on HP-10101"

    async def run() -> list[TurnReply]:
        card = await talking.respond(message)
        waiting = await talking.respond("yes")
        done = await talking.resume(Resume(ResumeKind.APPROVED, "AP-100001"), APPROVAL_TOKEN)
        return [card, waiting, done]

    card, waiting, done = anyio.run(run)
    assert card.asks_confirmation
    assert "AP-100001" in waiting.text
    assert done.result is not None
    assert any(a.get("approval_token") == APPROVAL_TOKEN for _, _, a in port.calls)
    finished = spans.get_finished_spans()
    exported = json.dumps([[s.name, dict(s.attributes or {}),
                            [[e.name, dict(e.attributes or {})] for e in s.events]]
                           for s in finished], default=str)  # fmt: skip
    for secret in (EMAIL, PHONE, CODE, APPROVAL_TOKEN, "Refund the blanket", "I'm"):
        assert secret not in exported
    assert len({s.context.trace_id for s in finished if s.parent is None}) == 3
    events = [e.name for s in finished for e in s.events]
    assert events.count("approval.requested") == 1
    assert events.count("approval.resumed") == 1


@pytest.mark.usefixtures("spans")
def test_the_exporter_redacts_what_other_code_sets_directly(spans: InMemorySpanExporter) -> None:
    with tracer().start_as_current_span("raw") as raw:
        raw.set_attribute("note", f"reach me at {EMAIL}")
        raw.set_attribute("approval_token", "anything")
        raw.add_event("said", {"text": f"call {PHONE}"})
    [exported] = spans.get_finished_spans()
    assert exported.attributes == {"note": "reach me at [EMAIL]", "approval_token": "[REDACTED]"}
    assert dict(exported.events[0].attributes or {}) == {"text": "call [PHONE]"}


def test_a_model_call_is_a_generation_span_with_usage_and_cost_and_no_content(
    spans: InMemorySpanExporter,
) -> None:
    raw: JsonObject = anthropic_message(
        stop_reason="end_turn", content=[{"type": "text", "text": "HP-10101 was delivered."}]
    )
    backend = Backend(adapter=AnthropicAdapter(), transport=lambda _params: raw)
    client = LlmClient(prices=PRICES, roles={S: RoleModels("claude-opus-5-5")},
                       backends={Provider.ANTHROPIC: backend})  # fmt: skip

    async def call_in_a_worker_thread() -> Decimal:
        with tracer().start_as_current_span("invoke_agent support"):
            response = await anyio.to_thread.run_sync(client.complete, S, LLM_REQUEST)
        return response.cost_usd

    cost = anyio.run(call_in_a_worker_thread)
    parent = by_name(spans.get_finished_spans(), "invoke_agent support")
    call = by_name(spans.get_finished_spans(), "chat claude-opus-5-5")
    assert call.parent is not None
    assert call.parent.span_id == parent.context.span_id
    attributes = dict(call.attributes or {})
    assert attributes["langfuse.observation.type"] == "generation"
    assert attributes["gen_ai.agent.name"] == "support"
    assert attributes["gen_ai.provider.name"] == "anthropic"
    assert attributes["gen_ai.usage.input_tokens"] == 2500
    assert attributes["gen_ai.usage.cost"] == pytest.approx(float(cost))
    assert "delivered" not in json.dumps(attributes)


def test_tracing_is_off_without_an_endpoint() -> None:
    settings = Settings.model_construct(otel_exporter_otlp_endpoint=None)
    assert otlp_exporter(settings) is None
    assert configure_tracing(settings, "relay-api") is None


def test_langfuse_gets_basic_auth_from_the_key_pair_and_the_real_time_header() -> None:
    settings = Settings.model_construct(
        otel_exporter_otlp_endpoint="http://localhost:3200/api/public/otel",
        langfuse_public_key=SecretStr("pk-lf-local"),
        langfuse_secret_key=SecretStr("sk-lf-local"),
    )
    basic = "cGstbGYtbG9jYWw6c2stbGYtbG9jYWw="  # base64("pk-lf-local:sk-lf-local")
    assert langfuse_headers(settings) == {
        "x-langfuse-ingestion-version": "4",
        "Authorization": f"Basic {basic}",
    }
    assert otlp_exporter(settings) is not None


@pytest.mark.usefixtures("spans")
def test_a_log_line_inside_a_span_carries_its_trace_and_span_ids() -> None:
    with tracer().start_as_current_span("turn") as current:
        record = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": f"to {EMAIL}"})
        entry = json.loads(JsonFormatter().format(record))
    context = current.get_span_context()
    assert entry["trace_id"] == format(context.trace_id, "032x")
    assert entry["span_id"] == format(context.span_id, "016x")
    assert entry["message"] == "to [EMAIL]"
