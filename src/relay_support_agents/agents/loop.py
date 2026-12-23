"""The tool loop the LLM agents share: call the model, run its tool calls, repeat.

The model ends a run with a structured answer (the agent's `output_schema`). Tool calls go
through the agent's `ToolCaller`, so the tool guard, the ledger and spotlighting apply to
every one. The loop never decides anything itself: it returns the answer, or None when the
model used up its rounds or ended without one.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

import anyio
from mcp_types import Tool

from relay_support_agents.agents.ports import ChatModel, ToolCaller
from relay_support_agents.llm.types import (
    Effort,
    JsonObject,
    LlmRequest,
    Message,
    Role,
    SystemNote,
    ToolResult,
    ToolSpec,
    UserText,
)


@dataclass(frozen=True)
class LoopSpec:
    """One agent's fixed settings."""

    role: Role
    system: str
    output_schema: JsonObject
    max_tokens: int
    max_rounds: int
    effort: Effort | None = None


@dataclass(frozen=True)
class LoopEnd:
    """The structured answer (None if there was none), what it cost, and why it stopped."""

    output: JsonObject | None
    cost_usd: Decimal
    out_of_rounds: bool = False


def tool_specs(tools: Sequence[Tool]) -> tuple[ToolSpec, ...]:
    """The agent's pinned MCP tools, as the model sees them."""
    return tuple(
        ToolSpec(
            name=tool.name,
            description=tool.description or tool.name,
            input_schema=dict(tool.input_schema),
        )
        for tool in tools
    )


async def run_loop(
    model: ChatModel,
    spec: LoopSpec,
    view: str,
    tools: ToolCaller,
    notes: tuple[str, ...] = (),
) -> LoopEnd:
    """Run until the model answers without a tool call, or the rounds run out.

    The system prompt and tools are the same bytes on every call (the cached prefix); the
    view, then any notes as mid-conversation system messages, come after them.
    """
    messages: list[Message] = [UserText(text=view), *(SystemNote(text=n) for n in notes)]
    specs = tool_specs(tools.definitions())
    cost = Decimal(0)
    for _ in range(spec.max_rounds):
        request = LlmRequest(
            system=spec.system,
            messages=tuple(messages),
            max_tokens=spec.max_tokens,
            tools=specs,
            output_schema=spec.output_schema,
            effort=spec.effort,
        )
        response = await anyio.to_thread.run_sync(model.complete, spec.role, request)
        cost += response.cost_usd
        if not response.tool_calls:
            return LoopEnd(response.output, cost)
        messages.append(response.assistant_turn)
        for call in response.tool_calls:
            content = await tools.call(call.name, call.arguments)
            messages.append(ToolResult(tool_call_id=call.id, content=content))
    return LoopEnd(None, cost, out_of_rounds=True)
