"""Turn an `LlmRequest` into Messages API parameters, and parse a Messages API response.

Design rules for current Claude models (design §8.4, engineering standards §3):

- no `temperature`, `top_p` or `top_k`, and no `thinking` parameter (adaptive by default);
- no `tool_choice`: forced tool choice is rejected, so tools are strict and the prompt steers;
- no assistant prefill;
- effort goes in `output_config.effort`, structured output in `output_config.format`;
- the stable prefix (tools, then system) is cached with `cache_control` on the system block.
"""

from typing import Any

from anthropic.types import Message as AnthropicMessage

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
    "end_turn": StopReason.END_TURN,
    "stop_sequence": StopReason.END_TURN,
    "tool_use": StopReason.TOOL_USE,
    "max_tokens": StopReason.MAX_TOKENS,
    "model_context_window_exceeded": StopReason.MAX_TOKENS,
    "refusal": StopReason.REFUSAL,
}


class NonStrictSchemaError(ValueError):
    """A tool or output schema that strict mode would not enforce."""


def check_strict_schema(schema: JsonObject, where: str) -> None:
    """Require what strict mode needs: a top-level object, every object closed with
    `additionalProperties: false`, and `required` naming only real properties.

    Optional properties are allowed: Claude's strict mode supports them. The Chat
    Completions adapter marks a tool strict only when every property is required.
    """
    if schema.get("type") != "object":
        raise NonStrictSchemaError(f"{where}: needs type object at the top")
    for path, node in object_nodes(schema, where):
        if node.get("additionalProperties") is not False:
            raise NonStrictSchemaError(f"{path}: needs additionalProperties false")
        unknown = set(node.get("required", [])) - set(node.get("properties", {}))
        if unknown:
            raise NonStrictSchemaError(f"{path}: requires unknown properties {sorted(unknown)}")


def object_nodes(node: Any, path: str) -> list[tuple[str, JsonObject]]:
    """Every object schema inside `node`, with where it is."""
    found: list[tuple[str, JsonObject]] = []
    if isinstance(node, dict):
        if node.get("type") == "object":
            found.append((path, node))
        for key, child in node.items():
            found += object_nodes(child, f"{path}.{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            found += object_nodes(child, f"{path}[{index}]")
    return found


class AnthropicAdapter:
    """The Messages API adapter."""

    provider = Provider.ANTHROPIC

    def build_params(self, model: str, request: LlmRequest) -> JsonObject:
        """The `messages.create` keyword arguments for this request."""
        system: JsonObject = {"type": "text", "text": request.system}
        if request.cache_prefix:
            system["cache_control"] = {"type": "ephemeral"}
        params: JsonObject = {
            "model": model,
            "max_tokens": request.max_tokens,
            "system": [system],
            "messages": render_messages(request.messages),
        }
        if request.tools:
            params["tools"] = [render_tool(tool) for tool in request.tools]
        output_config = render_output_config(request)
        if output_config:
            params["output_config"] = output_config
        return params

    def parse(self, raw: JsonObject) -> ParsedResponse:
        """Read a raw Messages API response (as recorded) into the neutral form."""
        message = AnthropicMessage.model_validate(raw)
        raw_stop = message.stop_reason or "none"
        content = tuple(block.to_dict() for block in message.content)
        return ParsedResponse(
            model=message.model,
            stop_reason=STOP_REASONS.get(raw_stop, StopReason.OTHER),
            raw_stop_reason=raw_stop,
            text="".join(block.text for block in message.content if block.type == "text"),
            tool_calls=tuple(
                ToolCall(id=block.id, name=block.name, arguments=dict(block.input))
                for block in message.content
                if block.type == "tool_use"
            ),
            usage=read_usage(message),
            assistant_turn=AssistantTurn(provider=Provider.ANTHROPIC, content=content),
        )


def render_tool(tool: ToolSpec) -> JsonObject:
    """A strict tool definition."""
    check_strict_schema(tool.input_schema, f"tool {tool.name}")
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "strict": True,
    }


def render_output_config(request: LlmRequest) -> JsonObject:
    """`output_config` with effort and a JSON schema for structured output, if any."""
    config: JsonObject = {}
    if request.effort is not None:
        config["effort"] = request.effort
    if request.output_schema is not None:
        check_strict_schema(request.output_schema, "output schema")
        config["format"] = {"type": "json_schema", "schema": request.output_schema}
    return config


def render_messages(messages: tuple[Message, ...]) -> list[JsonObject]:
    """Messages API turns; consecutive tool results share one user turn."""
    rendered: list[JsonObject] = []
    for message in messages:
        if isinstance(message, ToolResult):
            block = render_tool_result(message)
            if rendered and rendered[-1]["role"] == "user" and is_tool_result_turn(rendered[-1]):
                rendered[-1]["content"].append(block)
            else:
                rendered.append({"role": "user", "content": [block]})
        elif isinstance(message, UserText):
            rendered.append({"role": "user", "content": [{"type": "text", "text": message.text}]})
        elif isinstance(message, SystemNote):
            rendered.append({"role": "system", "content": [{"type": "text", "text": message.text}]})
        else:
            rendered.append(render_assistant(message))
    return rendered


def render_tool_result(message: ToolResult) -> JsonObject:
    """One `tool_result` block."""
    return {
        "type": "tool_result",
        "tool_use_id": message.tool_call_id,
        "content": message.content,
        "is_error": message.is_error,
    }


def is_tool_result_turn(turn: JsonObject) -> bool:
    """Whether a rendered user turn holds tool results."""
    content: list[JsonObject] = turn["content"]
    return all(block["type"] == "tool_result" for block in content)


def render_assistant(message: AssistantTurn) -> JsonObject:
    """A previous assistant turn, blocks unchanged (thinking blocks included)."""
    if message.provider is not Provider.ANTHROPIC:
        raise ValueError("an Anthropic model can't continue another provider's turn")
    return {"role": "assistant", "content": [dict(block) for block in message.content]}


def read_usage(message: AnthropicMessage) -> Usage:
    """Usage split by price: cache writes by duration, thinking counted within output."""
    usage = message.usage
    writes = usage.cache_creation
    write_5m = writes.ephemeral_5m_input_tokens if writes else usage.cache_creation_input_tokens
    write_1h = writes.ephemeral_1h_input_tokens if writes else 0
    details: Any = usage.output_tokens_details
    return Usage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_5m_tokens=write_5m or 0,
        cache_write_1h_tokens=write_1h or 0,
        thinking_tokens=getattr(details, "thinking_tokens", 0) or 0,
    )
