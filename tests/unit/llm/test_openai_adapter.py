"""The OpenAI adapter handles the simulator's text-only calls."""

import pytest

from relay_support_agents.llm.openai_adapter import OpenAiAdapter
from relay_support_agents.llm.types import AssistantTurn, Provider, StopReason, ToolResult, UserText
from tests.unit.llm.samples import REQUEST, openai_completion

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


def test_tools_and_tool_results_are_not_supported() -> None:
    with pytest.raises(NotImplementedError):
        ADAPTER.build_params("m", REQUEST)
    with pytest.raises(NotImplementedError):
        ADAPTER.build_params(
            "m",
            TEXT_REQUEST.model_copy(
                update={"messages": (ToolResult(tool_call_id="t", content="{}"),)}
            ),
        )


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
