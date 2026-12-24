"""Messages API parameters follow the current Claude rules; responses parse completely."""

from typing import Any

import pytest

from relay_support_agents.llm.anthropic_adapter import AnthropicAdapter, NonStrictSchemaError
from relay_support_agents.llm.types import (
    AssistantTurn,
    LlmRequest,
    Provider,
    StopReason,
    ToolResult,
    ToolSpec,
    UserText,
)
from tests.unit.llm.samples import GET_ORDER, REQUEST, anthropic_message

ADAPTER = AnthropicAdapter()


def test_params_have_no_sampling_thinking_or_forced_tool_choice() -> None:
    params = ADAPTER.build_params("claude-opus-5-5", REQUEST)

    assert not {"temperature", "top_p", "top_k", "tool_choice", "thinking"} & params.keys()
    assert params["model"] == "claude-opus-5-5"
    assert params["output_config"] == {"effort": "medium"}


def test_tools_are_strict_and_the_prefix_is_cached() -> None:
    params = ADAPTER.build_params("claude-opus-5-5", REQUEST)

    assert params["tools"][0]["strict"] is True
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_caching_can_be_turned_off() -> None:
    request = REQUEST.model_copy(update={"cache_prefix": False, "tools": (), "effort": None})

    params = ADAPTER.build_params("claude-opus-5-5", request)

    assert "cache_control" not in params["system"][0]
    assert "tools" not in params
    assert "output_config" not in params


def test_structured_output_uses_a_json_schema_format() -> None:
    schema = dict(GET_ORDER.input_schema)
    request = REQUEST.model_copy(update={"output_schema": schema, "effort": None})

    params = ADAPTER.build_params("claude-opus-5-5", request)

    assert params["output_config"] == {"format": {"type": "json_schema", "schema": schema}}


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
        {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": ["a", "b"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {"a": {"type": "object", "properties": {}}},
            "required": ["a"],
            "additionalProperties": False,
        },
    ],
)
def test_non_strict_schemas_are_refused(schema: dict[str, Any]) -> None:
    tool = ToolSpec(name="loose_tool", description="Use when testing.", input_schema=schema)

    with pytest.raises(NonStrictSchemaError):
        ADAPTER.build_params("m", REQUEST.model_copy(update={"tools": (tool,)}))
    with pytest.raises(NonStrictSchemaError):
        ADAPTER.build_params("m", REQUEST.model_copy(update={"output_schema": schema}))


def test_optional_properties_are_allowed() -> None:
    schema = {
        "type": "object",
        "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
        "required": ["a"],
        "additionalProperties": False,
    }
    tool = ToolSpec(name="optional_tool", description="Use when testing.", input_schema=schema)

    params = ADAPTER.build_params("m", REQUEST.model_copy(update={"tools": (tool,)}))

    assert params["tools"][0]["strict"] is True


def test_tool_results_share_one_turn_and_assistant_blocks_go_back_unchanged() -> None:
    turn = ADAPTER.parse(anthropic_message()).assistant_turn
    request = REQUEST.model_copy(
        update={
            "messages": (
                UserText(text="Check two orders."),
                turn,
                ToolResult(tool_call_id="toolu_1", content="{}"),
                ToolResult(tool_call_id="toolu_2", content="not found", is_error=True),
            )
        }
    )

    messages = ADAPTER.build_params("m", request)["messages"]

    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"] == list(turn.content)
    assert messages[1]["content"][0]["signature"] == "c3ludGhldGlj"
    assert [block["tool_use_id"] for block in messages[2]["content"]] == ["toolu_1", "toolu_2"]


def test_another_providers_turn_is_refused() -> None:
    turn = AssistantTurn(provider=Provider.OPENAI, content=({"type": "text", "text": "hi"},))
    request = REQUEST.model_copy(update={"messages": (UserText(text="x"), turn)})

    with pytest.raises(ValueError, match="another provider"):
        ADAPTER.build_params("m", request)


def test_parse_reads_text_tool_calls_and_usage() -> None:
    parsed = ADAPTER.parse(anthropic_message())

    assert parsed.stop_reason is StopReason.TOOL_USE
    assert parsed.text == "Let me look that up."
    assert parsed.tool_calls[0].name == "get_order"
    assert parsed.tool_calls[0].arguments == {"order_id": "HP-48213"}
    assert parsed.usage.cache_read_tokens == 3_500
    assert parsed.usage.thinking_tokens == 150
    assert parsed.assistant_turn.content[0]["type"] == "thinking"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("end_turn", StopReason.END_TURN),
        ("stop_sequence", StopReason.END_TURN),
        ("max_tokens", StopReason.MAX_TOKENS),
        ("model_context_window_exceeded", StopReason.MAX_TOKENS),
        ("refusal", StopReason.REFUSAL),
        ("pause_turn", StopReason.OTHER),
    ],
)
def test_stop_reasons_are_normalized(raw: str, expected: StopReason) -> None:
    content = [{"type": "text", "text": "x"}]

    assert (
        ADAPTER.parse(anthropic_message(stop_reason=raw, content=content)).stop_reason is expected
    )


def test_cache_writes_without_a_breakdown_count_as_five_minute_writes() -> None:
    usage = {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 700}

    parsed = ADAPTER.parse(anthropic_message(usage=usage))

    assert parsed.usage.cache_write_5m_tokens == 700
    assert parsed.usage.cache_write_1h_tokens == 0
    assert parsed.usage.thinking_tokens == 0


def test_requests_without_messages_are_invalid() -> None:
    with pytest.raises(ValueError, match="messages"):
        LlmRequest(system="s", messages=(), max_tokens=1)
