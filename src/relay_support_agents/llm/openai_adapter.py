"""Turn an `LlmRequest` into Chat Completions parameters, and parse the response.

Phase 1 uses OpenAI only for the user simulator, which needs plain text in and out, so
this adapter supports text turns only. Tools, tool results and structured output raise
`NotImplementedError` until an issue needs them.
"""

from openai.types.chat import ChatCompletion

from relay_support_agents.llm.types import (
    AssistantTurn,
    JsonObject,
    LlmRequest,
    Message,
    ParsedResponse,
    Provider,
    StopReason,
    SystemNote,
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


class OpenAiAdapter:
    """The Chat Completions adapter (text only)."""

    provider = Provider.OPENAI

    def build_params(self, model: str, request: LlmRequest) -> JsonObject:
        """The `chat.completions.create` keyword arguments for this request."""
        if request.tools or request.output_schema is not None:
            raise NotImplementedError("the OpenAI adapter supports text-only calls")
        system = {"role": "system", "content": request.system}
        return {
            "model": model,
            "max_completion_tokens": request.max_tokens,
            "messages": [system, *(render_message(message) for message in request.messages)],
        }

    def parse(self, raw: JsonObject) -> ParsedResponse:
        """Read a raw Chat Completions response (as recorded) into the neutral form."""
        completion = ChatCompletion.model_validate(raw)
        choice = completion.choices[0]
        text = choice.message.content or ""
        raw_stop: str = choice.finish_reason
        stop = STOP_REASONS.get(raw_stop, StopReason.OTHER)
        if choice.message.refusal:
            stop, raw_stop = StopReason.REFUSAL, "refusal"
        return ParsedResponse(
            model=completion.model,
            stop_reason=stop,
            raw_stop_reason=raw_stop,
            text=text,
            tool_calls=(),
            usage=read_usage(completion),
            assistant_turn=AssistantTurn(
                provider=Provider.OPENAI, content=({"type": "text", "text": text},)
            ),
        )


def render_message(message: Message) -> JsonObject:
    """One chat message."""
    if isinstance(message, UserText):
        return {"role": "user", "content": message.text}
    if isinstance(message, SystemNote):
        return {"role": "system", "content": message.text}
    if isinstance(message, AssistantTurn) and message.provider is Provider.OPENAI:
        text = "".join(str(block.get("text", "")) for block in message.content)
        return {"role": "assistant", "content": text}
    raise NotImplementedError("the OpenAI adapter supports its own text turns only")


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
