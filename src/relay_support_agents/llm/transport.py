"""Send provider parameters and get the raw response back: live, recording, or replay.

A transport takes the parameters an adapter built and returns the provider's raw response
as JSON. Recording sits at this layer, so a replayed response goes through the same
parsing and pricing as a live one, and replay never calls a provider: a missing recording
is an error, never a paid call.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import anthropic
import openai

from relay_support_agents.llm.types import JsonObject, Provider

RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})


class Transport(Protocol):
    """Sends one request's parameters and returns the raw response."""

    def __call__(self, params: JsonObject) -> JsonObject: ...


class LlmProviderError(RuntimeError):
    """The provider failed after the SDK's own retries. `retryable` allows a fallback."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class RecordingNotFoundError(LookupError):
    """Replay found no recording for a request (record it first)."""


@dataclass(frozen=True)
class AnthropicTransport:
    """Live Messages API calls. Retries with backoff and jitter come from the SDK."""

    client: anthropic.Anthropic

    def __call__(self, params: JsonObject) -> JsonObject:
        try:
            message: Any = self.client.messages.create(**params)
        except anthropic.APIStatusError as error:
            raise status_error(Provider.ANTHROPIC, error.status_code) from error
        except anthropic.APIConnectionError as error:
            raise LlmProviderError("anthropic: connection failed", retryable=True) from error
        result: JsonObject = message.to_dict()
        return result


@dataclass(frozen=True)
class OpenAiTransport:
    """Live Chat Completions calls (OpenAI or local Ollama). Retries come from the SDK."""

    client: openai.OpenAI
    provider: Provider = Provider.OPENAI

    def __call__(self, params: JsonObject) -> JsonObject:
        try:
            completion: Any = self.client.chat.completions.create(**params)
        except openai.APIStatusError as error:
            raise status_error(self.provider, error.status_code) from error
        except openai.APIConnectionError as error:
            raise LlmProviderError(f"{self.provider}: connection failed", retryable=True) from error
        result: JsonObject = completion.to_dict()
        return result


def status_error(provider: Provider, status: int) -> LlmProviderError:
    """An HTTP error as an `LlmProviderError`; overload and server errors are retryable."""
    return LlmProviderError(f"{provider}: HTTP {status}", retryable=status in RETRYABLE_STATUS)


def recording_key(provider: Provider, params: JsonObject) -> str:
    """A stable key for a request: a hash of its canonical JSON."""
    canonical = json.dumps(
        {"provider": provider, "request": params},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def recording_path(directory: Path, provider: Provider, params: JsonObject) -> Path:
    """Where the recording of a request lives."""
    return directory / provider / f"{recording_key(provider, params)}.json"


@dataclass(frozen=True)
class RecordingTransport:
    """Calls `inner` and saves the request and raw response for later replay."""

    inner: Transport
    provider: Provider
    directory: Path

    def __call__(self, params: JsonObject) -> JsonObject:
        response = self.inner(params)
        path = recording_path(self.directory, self.provider, params)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"provider": self.provider, "request": params, "response": response}
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return response


@dataclass(frozen=True)
class ReplayTransport:
    """Returns the recorded raw response for a request; never calls a provider."""

    provider: Provider
    directory: Path

    def __call__(self, params: JsonObject) -> JsonObject:
        path = recording_path(self.directory, self.provider, params)
        if not path.is_file():
            raise RecordingNotFoundError(f"no recording at {path}")
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["request"] != json.loads(json.dumps(params)):
            raise RecordingNotFoundError(f"{path} records a different request")
        response: JsonObject = record["response"]
        return response


@dataclass(frozen=True)
class CachingTransport:
    """Replays a recorded response; calls `inner` and records only when there is none.

    The cache key is the whole request, so any change in prompts, tools, history or model
    makes a fresh call. Used by the CI eval gate to skip calls for unchanged inputs.
    """

    inner: Transport
    provider: Provider
    directory: Path

    def __call__(self, params: JsonObject) -> JsonObject:
        try:
            return ReplayTransport(self.provider, self.directory)(params)
        except RecordingNotFoundError:
            return RecordingTransport(self.inner, self.provider, self.directory)(params)
