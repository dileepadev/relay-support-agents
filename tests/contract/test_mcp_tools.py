"""Contract snapshot of the MCP tool list: names, descriptions, schemas, annotations, scopes.

Agents pin a hash of the tools they load (#22), so any change here must be deliberate. To
accept a change, run `UPDATE_SNAPSHOTS=1 uv run pytest tests/contract` and commit the
updated snapshot with the change; policies/PERMISSIONS.md must still describe it.
"""

import json
import os
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.factory import adapter_for
from relay_support_agents.llm.types import LlmRequest, Provider, ToolSpec, UserText
from relay_support_agents.mcp_server.app import build_server
from relay_support_agents.mcp_server.tools.base import ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools

SNAPSHOT = Path(__file__).parent / "snapshots" / "mcp_tools.json"


async def tool_contract() -> list[dict[str, Any]]:
    deps = ToolDeps(
        connect=lambda: nullcontext(None),  # type: ignore[arg-type]
        sink=lambda _entry: None,
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    tools = [*build_read_tools(deps), *build_write_tools(deps)]
    scopes = {tool.name: tool.access.scope.value for tool in tools}
    listed = await build_server(tools).list_tools()
    return [
        {
            "name": tool.name,
            "scope": scopes[tool.name],
            "description": tool.description,
            "input_schema": tool.input_schema,
            "annotations": tool.annotations.model_dump(by_alias=True, exclude_none=True)
            if tool.annotations
            else None,
        }
        for tool in sorted(listed, key=lambda tool: tool.name)
    ]


@pytest.mark.anyio
async def test_the_tool_list_matches_the_snapshot() -> None:
    current = json.dumps(await tool_contract(), indent=2, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.write_text(current, encoding="utf-8")

    assert SNAPSHOT.read_text(encoding="utf-8") == current, (
        "The MCP tool list changed. If that is deliberate, run "
        "`UPDATE_SNAPSHOTS=1 uv run pytest tests/contract` and commit the snapshot."
    )


@pytest.mark.parametrize("provider", [Provider.ANTHROPIC, Provider.OLLAMA])
@pytest.mark.anyio
async def test_every_tool_renders_for_each_provider(provider: Provider) -> None:
    """A tool the adapters can't send would only fail on the first real model call (#111)."""
    specs = tuple(
        ToolSpec(name=t["name"], description=t["description"], input_schema=t["input_schema"])
        for t in await tool_contract()
    )
    request = LlmRequest(system="s", messages=(UserText(text="u"),), max_tokens=1, tools=specs)

    params = adapter_for(provider).build_params("model", request)

    assert len(params["tools"]) == len(specs)
