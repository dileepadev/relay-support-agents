"""Hand-written, synthetic provider responses in the shape the SDKs return."""

from typing import Any

from relay_support_agents.llm.types import LlmRequest, ToolSpec, UserText

GET_ORDER = ToolSpec(
    name="get_order",
    description="Use when the customer asks about one of their orders. Don't use for refunds.",
    input_schema={
        "type": "object",
        "properties": {"order_id": {"type": "string", "pattern": "^HP-\\d{5}$"}},
        "required": ["order_id"],
        "additionalProperties": False,
    },
)

REQUEST = LlmRequest(
    system="You are the Support agent for a synthetic demo store.",
    messages=(UserText(text="Where is order HP-48213?"),),
    max_tokens=1024,
    tools=(GET_ORDER,),
    effort="medium",
)


def anthropic_message(
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "tool_use",
    content: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A Messages API response with a thinking block and a tool call by default."""
    return {
        "id": "msg_synthetic_001",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content
        if content is not None
        else [
            {"type": "thinking", "thinking": "", "signature": "c3ludGhldGlj"},
            {"type": "text", "text": "Let me look that up."},
            {
                "type": "tool_use",
                "id": "toolu_synthetic_001",
                "name": "get_order",
                "input": {"order_id": "HP-48213"},
            },
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage
        or {
            "input_tokens": 2500,
            "output_tokens": 400,
            "cache_read_input_tokens": 3500,
            "cache_creation_input_tokens": 0,
            "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
            "output_tokens_details": {"thinking_tokens": 150},
        },
    }


def openai_completion(
    *,
    finish_reason: str = "stop",
    text: str | None = "I'd like a refund.",
    refusal: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A Chat Completions response with cached prompt tokens."""
    message: dict[str, Any] = {"role": "assistant", "content": text, "refusal": refusal}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-synthetic-001",
        "object": "chat.completion",
        "created": 1_766_400_000,
        "model": "simulator-model",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": message,
            }
        ],
        "usage": {
            "prompt_tokens": 1200,
            "completion_tokens": 80,
            "total_tokens": 1280,
            "prompt_tokens_details": {"cached_tokens": 1000},
            "completion_tokens_details": {"reasoning_tokens": 20},
        },
    }
