"""The Chat Completions adapter: OpenAI (the simulator) and a local Ollama server (#111)."""

import json

import pytest

from relay_support_agents.llm.anthropic_adapter import NonStrictSchemaError
from relay_support_agents.llm.openai_adapter import OpenAiAdapter
from relay_support_agents.llm.types import (
    AssistantTurn,
    Provider,
    StopReason,
    SystemNote,
    ToolResult,
    UserText,
)
from tests.unit.llm.samples import REQUEST, openai_completion

LOCAL = OpenAiAdapter(provider=Provider.OLLAMA)
SCHEMA = {
    "type": "object",
    "properties": {"intent": {"type": "string"}},
    "required": ["intent"],
    "additionalProperties": False,
}


def call(call_id: str, name: str, arguments: str) -> dict[str, object]:
    """A raw Chat Completions tool call."""
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


ADAPTER = OpenAiAdapter()
TEXT_REQUEST = REQUEST.model_copy(update={"tools": (), "effort": None})


def test_params_are_text_only_with_the_system_prompt_first() -> None:
    turn = AssistantTurn(provider=Provider.OPENAI, content=({"type": "text", "text": "Hi."},))
    request = TEXT_REQUEST.model_copy(
        update={"messages": (UserText(text="Hello"), turn, UserText(text="Refund?"))}
    )

    params = ADAPTER.build_params("simulator-model", request)

    assert params["max_completion_tokens"] == 1024
    assert not {"temperature", "top_p", "tool_choice"} & params.keys()
    assert [m["role"] for m in params["messages"]] == ["system", "user", "assistant", "user"]
    assert params["messages"][2]["content"] == "Hi."


def test_tools_are_strict_functions_and_effort_is_not_sent() -> None:
    params = LOCAL.build_params("qwen3:4b-instruct", REQUEST)

    tool = params["tools"][0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "get_order"
    assert tool["function"]["strict"] is True
    assert tool["function"]["parameters"] == REQUEST.tools[0].input_schema
    assert not {"effort", "reasoning_effort", "tool_choice"} & params.keys()


def test_structured_output_is_a_strict_json_schema() -> None:
    request = REQUEST.model_copy(update={"output_schema": SCHEMA, "tools": ()})
    params = LOCAL.build_params("m", request)

    assert params["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "output", "schema": SCHEMA, "strict": True},
    }


def test_ollama_with_tools_gets_the_schema_in_the_prompt() -> None:
    request = REQUEST.model_copy(update={"output_schema": SCHEMA})

    local = LOCAL.build_params("m", request)
    remote = ADAPTER.build_params("m", request)

    assert "response_format" not in local
    assert local["messages"][0]["content"].startswith(REQUEST.system)
    assert '"required":["intent"]' in local["messages"][0]["content"]
    assert remote["response_format"]["json_schema"]["schema"] == SCHEMA
    assert remote["messages"][0]["content"] == REQUEST.system


def test_a_loose_output_schema_is_refused() -> None:
    loose = {"type": "object", "properties": {"intent": {"type": "string"}}}
    with pytest.raises(NonStrictSchemaError):
        LOCAL.build_params("m", REQUEST.model_copy(update={"output_schema": loose}))


def test_tool_calls_round_trip_and_results_become_tool_messages() -> None:
    raw = openai_completion(
        finish_reason="tool_calls",
        text=None,
        tool_calls=[call("call_1", "get_order", '{"order_id": "HP-48213"}')],
    )
    parsed = LOCAL.parse(raw)
    assert parsed.stop_reason is StopReason.TOOL_USE
    assert parsed.tool_calls[0].arguments == {"order_id": "HP-48213"}
    request = REQUEST.model_copy(
        update={
            "messages": (
                UserText(text="Where is HP-48213?"),
                parsed.assistant_turn,
                ToolResult(tool_call_id="call_1", content='{"status": "shipped"}'),
                ToolResult(tool_call_id="call_2", content="not found", is_error=True),
                SystemNote(text="Stay on topic."),
            )
        }
    )

    messages = LOCAL.build_params("m", request)["messages"]

    assistant = messages[2]
    assert assistant["content"] == ""
    sent = assistant["tool_calls"][0]
    assert sent["id"] == "call_1"
    assert json.loads(sent["function"]["arguments"]) == {"order_id": "HP-48213"}
    shipped = '{"status": "shipped"}'
    assert messages[3] == {"role": "tool", "tool_call_id": "call_1", "content": shipped}
    assert messages[4]["content"] == "Error: not found"
    assert messages[5] == {"role": "system", "content": "Stay on topic."}


def test_tool_calls_win_over_a_stop_finish_reason() -> None:
    raw = openai_completion(finish_reason="stop", tool_calls=[call("c", "get_order", "{}")])

    assert LOCAL.parse(raw).stop_reason is StopReason.TOOL_USE


@pytest.mark.parametrize("arguments", ["not json", "[1, 2]"])
def test_arguments_that_are_not_an_object_become_empty(arguments: str) -> None:
    raw = openai_completion(tool_calls=[call("c", "get_order", arguments)])

    assert LOCAL.parse(raw).tool_calls[0].arguments == {}


def test_another_providers_turn_is_refused() -> None:
    turn = AssistantTurn(provider=Provider.OPENAI, content=({"type": "text", "text": "Hi."},))
    request = TEXT_REQUEST.model_copy(update={"messages": (UserText(text="Hello"), turn)})

    with pytest.raises(ValueError, match="another provider"):
        LOCAL.build_params("m", request)


def test_parse_takes_cached_tokens_out_of_the_input() -> None:
    parsed = ADAPTER.parse(openai_completion())

    assert parsed.stop_reason is StopReason.END_TURN
    assert parsed.text == "I'd like a refund."
    assert parsed.usage.input_tokens == 200
    assert parsed.usage.cache_read_tokens == 1_000
    assert parsed.usage.thinking_tokens == 20


@pytest.mark.parametrize(
    ("finish_reason", "refusal", "expected"),
    [
        ("length", None, StopReason.MAX_TOKENS),
        ("content_filter", None, StopReason.REFUSAL),
        ("stop", "I can't help with that.", StopReason.REFUSAL),
    ],
)
def test_stop_reasons_and_refusals(
    finish_reason: str, refusal: str | None, expected: StopReason
) -> None:
    raw = openai_completion(finish_reason=finish_reason, refusal=refusal)

    assert ADAPTER.parse(raw).stop_reason is expected


def test_a_response_without_usage_is_refused() -> None:
    raw = openai_completion()
    del raw["usage"]

    with pytest.raises(ValueError, match="usage"):
        ADAPTER.parse(raw)


def test_only_a_listed_local_model_gets_a_reasoning_effort() -> None:
    """`OLLAMA_REASONING` (ablation E8): thinking on or off for one local model, nowhere else."""
    thinking = OpenAiAdapter(provider=Provider.OLLAMA, reasoning={"qwen3:4b": "none"})
    assert thinking.build_params("qwen3:4b", TEXT_REQUEST)["reasoning_effort"] == "none"
    assert "reasoning_effort" not in thinking.build_params("qwen3:4b-instruct", TEXT_REQUEST)
    assert "reasoning_effort" not in LOCAL.build_params("qwen3:4b", TEXT_REQUEST)
    hosted = OpenAiAdapter(reasoning={"qwen3:4b": "high"})
    assert "reasoning_effort" not in hosted.build_params("qwen3:4b", TEXT_REQUEST)
