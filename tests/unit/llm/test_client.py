"""The client prices calls, checks `stop_reason`, falls back once, and replays exactly."""

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pytest

from relay_support_agents.llm.anthropic_adapter import AnthropicAdapter
from relay_support_agents.llm.client import (
    Backend,
    LlmClient,
    LlmRefusalError,
    LlmTruncatedError,
    LlmUnexpectedStopError,
    RoleModels,
)
from relay_support_agents.llm.openai_adapter import OpenAiAdapter
from relay_support_agents.llm.pricing import load_price_table
from relay_support_agents.llm.transport import LlmProviderError, ReplayTransport
from relay_support_agents.llm.types import JsonObject, Provider, Role, StopReason, ToolCall
from tests.unit.llm.samples import GET_ORDER, REQUEST, anthropic_message

ROOT = Path(__file__).parents[3]
PRICES = load_price_table(ROOT / "config" / "pricing.yaml")
RECORDINGS = ROOT / "tests" / "recordings"
SUPPORT = {Role.SUPPORT: RoleModels("claude-opus-5-5", "claude-sonnet-5-5")}
# 2,500 x $4 + 400 x $20 + 3,500 x $0.20 (cache read), per million: Opus 5.5 prices.
SAMPLE_COST = Decimal("0.0187")
DONE = [{"type": "text", "text": "Done."}]


@dataclass
class ScriptedTransport:
    """Returns (or raises) one scripted result per call, and keeps the parameters."""

    results: list[JsonObject | Exception]
    calls: list[JsonObject] = field(default_factory=list)

    def __call__(self, params: JsonObject) -> JsonObject:
        self.calls.append(params)
        result = self.results[len(self.calls) - 1]
        if isinstance(result, Exception):
            raise result
        return result


def client_with(
    transport: ScriptedTransport, roles: dict[Role, RoleModels] | None = None
) -> LlmClient:
    backend = Backend(adapter=AnthropicAdapter(), transport=transport)
    return LlmClient(prices=PRICES, roles=roles or SUPPORT, backends={Provider.ANTHROPIC: backend})


def test_a_recorded_response_replays_exactly_and_is_priced_from_usage() -> None:
    transport = ReplayTransport(provider=Provider.ANTHROPIC, directory=RECORDINGS)
    client = LlmClient(
        prices=PRICES,
        roles=SUPPORT,
        backends={Provider.ANTHROPIC: Backend(adapter=AnthropicAdapter(), transport=transport)},
    )

    first = client.complete(Role.SUPPORT, REQUEST)
    second = client.complete(Role.SUPPORT, REQUEST)

    assert first == second
    assert first.model == "claude-opus-5-5"
    assert first.used_fallback is False
    assert first.stop_reason is StopReason.TOOL_USE
    assert first.tool_calls == (
        ToolCall(id="toolu_synthetic_001", name="get_order", arguments={"order_id": "HP-48213"}),
    )
    assert first.cost_usd == SAMPLE_COST


def test_a_refusal_falls_back_once_and_counts_both_calls() -> None:
    sonnet_done = anthropic_message(model="claude-sonnet-5-5", stop_reason="end_turn", content=DONE)
    transport = ScriptedTransport([anthropic_message(stop_reason="refusal"), sonnet_done])

    response = client_with(transport).complete(Role.SUPPORT, REQUEST)

    assert [call["model"] for call in transport.calls] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert response.used_fallback is True
    # Sonnet 5.5: 2,500 x $2 + 400 x $10 + 3,500 x $0.10, per million, plus the refused call.
    assert response.cost_usd == SAMPLE_COST + Decimal("0.00935")


def test_a_refusal_without_a_fallback_is_raised() -> None:
    transport = ScriptedTransport([anthropic_message(stop_reason="refusal")])
    roles = {Role.SUPPORT: RoleModels("claude-opus-5-5")}

    with pytest.raises(LlmRefusalError) as raised:
        client_with(transport, roles).complete(Role.SUPPORT, REQUEST)

    assert raised.value.response.cost_usd == SAMPLE_COST


def test_a_refused_fallback_is_raised() -> None:
    refusal = anthropic_message(stop_reason="refusal")
    transport = ScriptedTransport([refusal, {**refusal, "model": "claude-sonnet-5-5"}])

    with pytest.raises(LlmRefusalError):
        client_with(transport).complete(Role.SUPPORT, REQUEST)


def test_a_retryable_provider_failure_falls_back() -> None:
    done = anthropic_message(stop_reason="end_turn", content=DONE)
    transport = ScriptedTransport([LlmProviderError("overloaded", retryable=True), done])

    response = client_with(transport).complete(Role.SUPPORT, REQUEST)

    assert response.model == "claude-sonnet-5-5"
    assert response.text == "Done."


def test_a_bad_request_does_not_fall_back() -> None:
    transport = ScriptedTransport([LlmProviderError("HTTP 400", retryable=False)])

    with pytest.raises(LlmProviderError):
        client_with(transport).complete(Role.SUPPORT, REQUEST)

    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    ("stop_reason", "error"),
    [("max_tokens", LlmTruncatedError), ("pause_turn", LlmUnexpectedStopError)],
)
def test_unusable_stops_are_raised_without_a_fallback(
    stop_reason: str, error: type[Exception]
) -> None:
    transport = ScriptedTransport([anthropic_message(stop_reason=stop_reason, content=DONE)])

    with pytest.raises(error):
        client_with(transport).complete(Role.SUPPORT, REQUEST)

    assert len(transport.calls) == 1


def test_structured_output_is_parsed() -> None:
    text = [{"type": "text", "text": '{"order_id": "HP-48213"}'}]
    transport = ScriptedTransport([anthropic_message(stop_reason="end_turn", content=text)])
    request = REQUEST.model_copy(update={"output_schema": dict(GET_ORDER.input_schema)})

    response = client_with(transport).complete(Role.SUPPORT, request)

    assert response.output == {"order_id": "HP-48213"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('```json\n{"order_id": "HP-48213"}\n```', {"order_id": "HP-48213"}),
        ("The order is on its way.", None),
        ('["HP-48213"]', None),
    ],
)
def test_fenced_output_is_read_and_non_objects_are_no_answer(
    text: str, expected: JsonObject | None
) -> None:
    content = [{"type": "text", "text": text}]
    transport = ScriptedTransport([anthropic_message(stop_reason="end_turn", content=content)])
    request = REQUEST.model_copy(update={"output_schema": dict(GET_ORDER.input_schema)})

    response = client_with(transport).complete(Role.SUPPORT, request)

    assert response.output == expected


def test_an_unconfigured_role_is_refused() -> None:
    with pytest.raises(ValueError, match="no model"):
        client_with(ScriptedTransport([])).complete(Role.JUDGE, REQUEST)


def test_a_fallback_on_another_provider_is_refused() -> None:
    table = PRICES.model_copy(
        update={
            "models": {
                **PRICES.models,
                "sim": PRICES.get("claude-opus-5-5").model_copy(
                    update={"provider": Provider.OPENAI}
                ),
            }
        }
    )
    backends = {
        Provider.ANTHROPIC: Backend(AnthropicAdapter(), ScriptedTransport([])),
        Provider.OPENAI: Backend(OpenAiAdapter(), ScriptedTransport([])),
    }

    with pytest.raises(ValueError, match="fallback"):
        LlmClient(
            prices=table,
            roles={Role.SUPPORT: RoleModels("claude-opus-5-5", "sim")},
            backends=backends,
        )


def test_a_model_without_a_backend_is_refused() -> None:
    with pytest.raises(ValueError, match="no backend"):
        LlmClient(prices=PRICES, roles=SUPPORT, backends={})
