"""Scripted model turns for demos and the end-to-end test (`LLM_MODE=scripted`).

A script is a YAML file of model turns per role, played in order. It never calls a provider
and costs nothing. Everything else is real: the graph, guards, MCP server, policy engine and
database. A script that runs out raises `LlmProviderError`, which the agents treat like a
provider outage (escalation in code).

```yaml
router:
  - text: '{"next": "support", "intent": "refund", "reason": "classified_intent"}'
support:
  - tool_calls: [{name: get_order, arguments: {order_id: HP-10101}}]
  - output: {kind: reply, reply: "It was delivered.", request: null, escalate: null}
```
"""

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from relay_support_agents.llm.transport import LlmProviderError
from relay_support_agents.llm.types import (
    AssistantTurn,
    LlmRequest,
    LlmResponse,
    Provider,
    Role,
    StopReason,
    ToolCall,
    Usage,
)

SCRIPTED_MODEL = "scripted"


def scripted_response(role: Role, step: dict[str, Any], index: int) -> LlmResponse:
    """One model turn from a script step: `text`, `output` or `tool_calls`."""
    calls = tuple(
        ToolCall(id=f"s{index}-{n}", name=call["name"], arguments=call.get("arguments", {}))
        for n, call in enumerate(step.get("tool_calls", []))
    )
    output = step.get("output")
    text = step.get("text") or (json.dumps(output) if output is not None else "")
    blocks: tuple[dict[str, Any], ...] = ({"type": "text", "text": text or "..."},)
    return LlmResponse(
        role=role,
        provider=Provider.ANTHROPIC,
        model=SCRIPTED_MODEL,
        used_fallback=False,
        stop_reason=StopReason.TOOL_USE if calls else StopReason.END_TURN,
        text=text,
        tool_calls=calls,
        output=output,
        usage=Usage(input_tokens=0, output_tokens=0),
        cost_usd=Decimal(0),
        assistant_turn=AssistantTurn(provider=Provider.ANTHROPIC, content=blocks),
    )


def load_script(path: Path) -> dict[Role, list[LlmResponse]]:
    """A script file as model turns per role."""
    return parse_script(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def parse_script(raw: dict[str, list[dict[str, Any]]]) -> dict[Role, list[LlmResponse]]:
    """Model turns per role from parsed YAML."""
    return {
        Role(role): [scripted_response(Role(role), step, i) for i, step in enumerate(steps)]
        for role, steps in raw.items()
    }


@dataclass
class ScriptedChatModel:
    """A `ChatModel` that plays one script; one instance per conversation."""

    script: dict[Role, list[LlmResponse]]
    played: dict[Role, int] = field(default_factory=dict)

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        turns = self.script.get(role, [])
        index = self.played.get(role, 0)
        if index >= len(turns):
            raise LlmProviderError(f"the script has no more {role.value} turns", retryable=False)
        self.played[role] = index + 1
        return turns[index]


def script_for(directory: Path, customer_id: str) -> ScriptedChatModel:
    """The demo persona's script (`<customer_id>.yaml`), or an empty one."""
    path = directory / f"{customer_id}.yaml"
    return ScriptedChatModel(load_script(path) if path.is_file() else {})
