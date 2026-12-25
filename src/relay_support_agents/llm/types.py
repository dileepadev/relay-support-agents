"""Neutral types shared by every LLM call, independent of the provider SDKs."""

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

JsonObject = dict[str, Any]


class Provider(StrEnum):
    """Which provider SDK serves a model (from `config/pricing.yaml`)."""

    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    OLLAMA = "ollama"


class Role(StrEnum):
    """Who makes the call; each role has its own model and optional fallback model."""

    ROUTER = "router"
    SUPPORT = "support"
    ACTIONS = "actions"
    ESCALATION = "escalation"
    SIMULATOR = "simulator"
    JUDGE = "judge"


class StopReason(StrEnum):
    """The provider's stop reason, normalized."""

    END_TURN = "end_turn"
    TOOL_USE = "tool_use"
    MAX_TOKENS = "max_tokens"
    REFUSAL = "refusal"
    OTHER = "other"


Effort = Literal["low", "medium", "high", "xhigh", "max"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class UserText(_Frozen):
    """A user turn of plain text."""

    kind: Literal["user_text"] = "user_text"
    text: str = Field(min_length=1)


class AssistantTurn(_Frozen):
    """A previous assistant turn, sent back unchanged.

    `content` holds the provider's own content blocks (thinking blocks included), so they
    go back to the same provider exactly as they came.
    """

    kind: Literal["assistant_turn"] = "assistant_turn"
    provider: Provider
    content: tuple[JsonObject, ...]


class ToolResult(_Frozen):
    """The result of one tool call, answering a `ToolCall` from the previous turn."""

    kind: Literal["tool_result"] = "tool_result"
    tool_call_id: str = Field(min_length=1)
    content: str
    is_error: bool = False


class SystemNote(_Frozen):
    """An operator notice, sent as a mid-conversation `system` message (design §8.10).

    The cached prefix (tools, top-level system) stays byte-identical; the note applies from
    its position on. The Messages API needs it right after a user turn or tool results.
    """

    kind: Literal["system_note"] = "system_note"
    text: str = Field(min_length=1)


Message = UserText | AssistantTurn | ToolResult | SystemNote


class ToolSpec(_Frozen):
    """A tool the model may call. Its schema must be strict (see `anthropic_adapter`)."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    description: str = Field(min_length=1)
    input_schema: JsonObject


class LlmRequest(_Frozen):
    """One model call, without the model: the client picks it from the caller's role.

    There are no sampling parameters and no forced tool choice: current Claude models
    reject them (design §8.4, engineering standards §3).
    """

    system: str = Field(min_length=1)
    messages: tuple[Message, ...] = Field(min_length=1)
    max_tokens: int = Field(gt=0)
    tools: tuple[ToolSpec, ...] = ()
    output_schema: JsonObject | None = None
    effort: Effort | None = None
    cache_prefix: bool = True

    @model_validator(mode="after")
    def notes_follow_user_turns(self) -> "LlmRequest":
        """Where the Messages API takes a system note: after a user turn or tool results,
        and before an assistant turn or the end of the messages."""
        padded = (None, *self.messages, None)
        for previous, message, following in zip(padded, padded[1:], padded[2:], strict=False):
            if not isinstance(message, SystemNote):
                continue
            if not isinstance(previous, UserText | ToolResult | SystemNote):
                raise ValueError("a system note must follow a user turn or tool results")
            if not isinstance(following, AssistantTurn | SystemNote | None):
                raise ValueError("a system note must come before an assistant turn or the end")
        return self


class ToolCall(_Frozen):
    """A tool call the model asked for."""

    id: str
    name: str
    arguments: JsonObject


class Usage(_Frozen):
    """Token counts from a response, split the way they are priced.

    `input_tokens` excludes cache reads and writes. `output_tokens` includes thinking
    tokens, which bill as output; `thinking_tokens` is the part of it spent thinking.
    """

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_5m_tokens: int = Field(default=0, ge=0)
    cache_write_1h_tokens: int = Field(default=0, ge=0)
    thinking_tokens: int = Field(default=0, ge=0)

    @property
    def prompt_tokens(self) -> int:
        """Every input token of the request, cached or not."""
        return (
            self.input_tokens
            + self.cache_read_tokens
            + self.cache_write_5m_tokens
            + self.cache_write_1h_tokens
        )


class ParsedResponse(_Frozen):
    """What an adapter reads from a provider response, before the client prices it."""

    model: str
    stop_reason: StopReason
    raw_stop_reason: str
    text: str
    tool_calls: tuple[ToolCall, ...]
    usage: Usage
    assistant_turn: AssistantTurn


class LlmResponse(_Frozen):
    """A completed call: the parsed response, its cost, and which model answered."""

    role: Role
    provider: Provider
    model: str
    used_fallback: bool
    stop_reason: StopReason
    text: str
    tool_calls: tuple[ToolCall, ...]
    output: JsonObject | None
    usage: Usage
    cost_usd: Decimal
    assistant_turn: AssistantTurn
