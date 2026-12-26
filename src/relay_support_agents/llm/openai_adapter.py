"""Turn an `LlmRequest` into Chat Completions parameters, and parse the response.

Two providers speak Chat Completions: OpenAI (the user simulator) and a local Ollama
server (#111), which runs every role on an open model at no cost. Both get the same
parameters:

- tools are functions, strict when every property is required (Chat Completions' rule);
  tool results are `tool` messages;
- structured output is a strict `json_schema` response format, except on Ollama with tools,
  which refuses the two together: there the schema is an instruction in the system prompt;
- no sampling parameters and no forced tool choice, as for Claude (design §8.4);
- `effort` is not sent: Chat Completions only has it for reasoning models. A local model
  listed in `reasoning` gets its `reasoning_effort` instead (`OLLAMA_REASONING`, ablation E8),
  which turns a hybrid model's thinking on or off.

An assistant turn is stored as neutral blocks (`text` and `tool_call`), so it can be sent
back to the same provider unchanged.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from openai.types.chat import ChatCompletion

from relay_support_agents.llm.anthropic_adapter import check_strict_schema, object_nodes
from relay_support_agents.llm.types import (
    AssistantTurn,
    JsonObject,
    LlmRequest,
    Message,
    ParsedResponse,
    Provider,
    StopReason,
    SystemNote,
    ToolCall,
    ToolResult,
    ToolSpec,
    Usage,
    UserText,
)

STOP_REASONS = {
    "stop": StopReason.END_TURN,
    "tool_calls": StopReason.TOOL_USE,
    "function_call": StopReason.TOOL_USE,
    "length": StopReason.MAX_TOKENS,
    "content_filter": StopReason.REFUSAL,
}

ERROR_PREFIX = "Error: "


@dataclass(frozen=True)
class OpenAiAdapter:
    """The Chat Completions adapter, for OpenAI or a local OpenAI-compatible server."""

    provider: Provider = Provider.OPENAI
    reasoning: Mapping[str, str] = field(default_factory=dict)  # Ollama model -> reasoning_effort

    def build_params(self, model: str, request: LlmRequest) -> JsonObject:
        """The `chat.completions.create` keyword arguments for this request."""
        schema = request.output_schema
        if schema is not None:
            check_strict_schema(schema, "output schema")
        # Ollama refuses `response_format` together with tools, so the schema goes in the
        # system prompt there, and a reply that isn't valid JSON counts as no answer.
        in_prompt = schema is not None and bool(request.tools) and self.provider is Provider.OLLAMA
        content = request.system + (schema_instruction(schema) if in_prompt and schema else "")
        params: JsonObject = {
            "model": model,
            "max_completion_tokens": request.max_tokens,
            "messages": [
                {"role": "system", "content": content},
                *self.render_messages(request.messages),
            ],
        }
        if request.tools:
            params["tools"] = [render_tool(tool) for tool in request.tools]
        if self.provider is Provider.OLLAMA and model in self.reasoning:
            params["reasoning_effort"] = self.reasoning[model]
        if schema is not None and not in_prompt:
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": schema, "strict": True},
            }
        return params

    def parse(self, raw: JsonObject) -> ParsedResponse:
        """Read a raw Chat Completions response (as recorded) into the neutral form."""
        completion = ChatCompletion.model_validate(raw)
        choice = completion.choices[0]
        text = choice.message.content or ""
        calls = tuple(read_tool_call(call) for call in choice.message.tool_calls or ())
        raw_stop: str = choice.finish_reason
        stop = STOP_REASONS.get(raw_stop, StopReason.OTHER)
        if calls:  # some local servers report "stop" alongside tool calls
            stop = StopReason.TOOL_USE
        if choice.message.refusal:
            stop, raw_stop = StopReason.REFUSAL, "refusal"
        blocks: list[JsonObject] = [{"type": "text", "text": text}] if text else []
        blocks += [tool_call_block(call) for call in calls]
        return ParsedResponse(
            model=completion.model,
            stop_reason=stop,
            raw_stop_reason=raw_stop,
            text=text,
            tool_calls=calls,
            usage=read_usage(completion),
            assistant_turn=AssistantTurn(provider=self.provider, content=tuple(blocks)),
        )

    def render_messages(self, messages: tuple[Message, ...]) -> list[JsonObject]:
        """Chat messages, in order."""
        return [self.render_message(message) for message in messages]

    def render_message(self, message: Message) -> JsonObject:
        """One chat message."""
        if isinstance(message, UserText):
            return {"role": "user", "content": message.text}
        if isinstance(message, SystemNote):
            return {"role": "system", "content": message.text}
        if isinstance(message, ToolResult):
            content = ERROR_PREFIX + message.content if message.is_error else message.content
            return {"role": "tool", "tool_call_id": message.tool_call_id, "content": content}
        if message.provider is not self.provider:
            raise ValueError(f"a {self.provider} model can't continue another provider's turn")
        return render_assistant(message)


def schema_instruction(schema: JsonObject) -> str:
    """The output schema as an instruction, for a server that can't enforce it with tools."""
    return (
        "\n\nWhen you answer without calling a tool, reply with only a JSON object, with no "
        "other text, that matches this JSON Schema:\n"
        + json.dumps(schema, sort_keys=True, separators=(",", ":"))
    )


def render_tool(tool: ToolSpec) -> JsonObject:
    """A function tool; strict when every property is required, as Chat Completions needs."""
    check_strict_schema(tool.input_schema, f"tool {tool.name}")
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
            "strict": all_required(tool.input_schema),
        },
    }


def all_required(schema: JsonObject) -> bool:
    """Whether every property of every object in the schema is required."""
    return all(
        set(node.get("properties", {})) == set(node.get("required", []))
        for _, node in object_nodes(schema, "schema")
    )


def render_assistant(message: AssistantTurn) -> JsonObject:
    """A previous assistant turn: its text and tool calls."""
    text = "".join(str(b["text"]) for b in message.content if b.get("type") == "text")
    calls = [
        {
            "id": block["id"],
            "type": "function",
            "function": {"name": block["name"], "arguments": json.dumps(block["arguments"])},
        }
        for block in message.content
        if block.get("type") == "tool_call"
    ]
    rendered: JsonObject = {"role": "assistant", "content": text}
    if calls:
        rendered["tool_calls"] = calls
    return rendered


def read_tool_call(call: Any) -> ToolCall:
    """A tool call. Arguments that aren't a JSON object become `{}`, which the strict
    schema check in the tool layer then refuses, so the model is told and can retry."""
    try:
        arguments = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    return ToolCall(id=call.id, name=call.function.name, arguments=arguments)


def tool_call_block(call: ToolCall) -> JsonObject:
    """A tool call as a neutral content block."""
    return {"type": "tool_call", "id": call.id, "name": call.name, "arguments": call.arguments}


def read_usage(completion: ChatCompletion) -> Usage:
    """Usage split by price; `prompt_tokens` includes cached tokens, so they are taken out."""
    usage = completion.usage
    if usage is None:
        raise ValueError("the response has no usage, so it can't be priced")
    prompt = usage.prompt_tokens_details
    cached = (prompt.cached_tokens or 0) if prompt else 0
    written = (getattr(prompt, "cache_write_tokens", 0) or 0) if prompt else 0
    completion_details = usage.completion_tokens_details
    reasoning = (completion_details.reasoning_tokens or 0) if completion_details else 0
    return Usage(
        input_tokens=usage.prompt_tokens - cached - written,
        output_tokens=usage.completion_tokens,
        cache_read_tokens=cached,
        cache_write_5m_tokens=written,
        thinking_tokens=reasoning,
    )
