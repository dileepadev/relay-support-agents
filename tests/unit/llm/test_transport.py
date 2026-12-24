"""Recording, replay and live transports; replay never calls a provider."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import openai
import pytest

from relay_support_agents.llm.transport import (
    AnthropicTransport,
    CachingTransport,
    LlmProviderError,
    OpenAiTransport,
    RecordingNotFoundError,
    RecordingTransport,
    ReplayTransport,
    recording_key,
    recording_path,
)
from relay_support_agents.llm.types import JsonObject, Provider
from tests.unit.llm.samples import anthropic_message, openai_completion

PARAMS: JsonObject = {"model": "m", "max_tokens": 10, "messages": [{"role": "user"}]}
REQUEST = httpx2.Request("POST", "https://llm.invalid/v1")


@dataclass
class FakeTransport:
    response: JsonObject
    calls: list[JsonObject] = field(default_factory=list)

    def __call__(self, params: JsonObject) -> JsonObject:
        self.calls.append(params)
        return self.response


def test_the_key_ignores_key_order_but_not_values() -> None:
    reordered = {"messages": [{"role": "user"}], "max_tokens": 10, "model": "m"}

    assert recording_key(Provider.ANTHROPIC, PARAMS) == recording_key(Provider.ANTHROPIC, reordered)
    assert recording_key(Provider.ANTHROPIC, PARAMS) != recording_key(Provider.OPENAI, PARAMS)
    assert recording_key(Provider.ANTHROPIC, PARAMS) != recording_key(
        Provider.ANTHROPIC, {**PARAMS, "max_tokens": 11}
    )


def test_a_recorded_response_replays_exactly(tmp_path: Path) -> None:
    live = FakeTransport(anthropic_message())
    recorded = RecordingTransport(inner=live, provider=Provider.ANTHROPIC, directory=tmp_path)(
        PARAMS
    )

    replayed = ReplayTransport(provider=Provider.ANTHROPIC, directory=tmp_path)(PARAMS)

    assert replayed == recorded == anthropic_message()
    assert live.calls == [PARAMS]


def test_the_cache_calls_once_per_request_and_replays_after(tmp_path: Path) -> None:
    live = FakeTransport(anthropic_message())
    cached = CachingTransport(inner=live, provider=Provider.ANTHROPIC, directory=tmp_path)

    first = cached(PARAMS)
    again = cached(PARAMS)
    other = cached({**PARAMS, "max_tokens": 11})

    assert first == again == other == anthropic_message()
    assert live.calls == [PARAMS, {**PARAMS, "max_tokens": 11}]  # the repeat was replayed


def test_replay_without_a_recording_fails_instead_of_calling(tmp_path: Path) -> None:
    with pytest.raises(RecordingNotFoundError, match="no recording"):
        ReplayTransport(provider=Provider.ANTHROPIC, directory=tmp_path)(PARAMS)


def test_replay_refuses_a_recording_of_another_request(tmp_path: Path) -> None:
    path = recording_path(tmp_path, Provider.ANTHROPIC, PARAMS)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"request": {"model": "other"}, "response": {}}), encoding="utf-8")

    with pytest.raises(RecordingNotFoundError, match="different request"):
        ReplayTransport(provider=Provider.ANTHROPIC, directory=tmp_path)(PARAMS)


@dataclass
class FakeSdkResult:
    data: JsonObject

    def to_dict(self) -> JsonObject:
        return self.data


@dataclass
class FakeEndpoint:
    result: Any

    def create(self, **_params: Any) -> Any:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@dataclass
class FakeAnthropic:
    messages: FakeEndpoint


@dataclass
class FakeChat:
    completions: FakeEndpoint


@dataclass
class FakeOpenAi:
    chat: FakeChat


def anthropic_transport(result: Any) -> AnthropicTransport:
    client: Any = FakeAnthropic(FakeEndpoint(result))
    return AnthropicTransport(client)


def openai_transport(result: Any) -> OpenAiTransport:
    client: Any = FakeOpenAi(FakeChat(FakeEndpoint(result)))
    return OpenAiTransport(client)


def test_live_transports_return_the_raw_response() -> None:
    assert anthropic_transport(FakeSdkResult(anthropic_message()))(PARAMS) == anthropic_message()
    assert openai_transport(FakeSdkResult(openai_completion()))(PARAMS) == openai_completion()


@pytest.mark.parametrize(("status", "retryable"), [(529, True), (500, True), (400, False)])
def test_http_errors_say_whether_a_fallback_may_help(status: int, retryable: bool) -> None:
    response = httpx2.Response(status, request=REQUEST)
    errors: list[AnthropicTransport | OpenAiTransport] = [
        anthropic_transport(anthropic.APIStatusError("x", response=response, body=None)),
        openai_transport(openai.APIStatusError("x", response=response, body=None)),
    ]

    for transport in errors:
        with pytest.raises(LlmProviderError) as raised:
            transport(PARAMS)
        assert raised.value.retryable is retryable


def test_connection_failures_are_retryable() -> None:
    errors: list[AnthropicTransport | OpenAiTransport] = [
        anthropic_transport(anthropic.APIConnectionError(request=REQUEST)),
        openai_transport(openai.APIConnectionError(request=REQUEST)),
    ]

    for transport in errors:
        with pytest.raises(LlmProviderError) as raised:
            transport(PARAMS)
        assert raised.value.retryable is True
