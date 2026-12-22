"""Tool-definition pinning (design §8.3): refuse to start if a tool definition changed.

Each agent stores a hash of the tools it loads: names, descriptions and input schemas. If
the server's definitions change unexpectedly (a "rug pull"), the agent refuses to start and
logs a security event. After a deliberate change, regenerate the pins:

    uv run python -m relay_support_agents.agents.pinning --write
"""

import argparse
import asyncio
import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp_types import Tool

from relay_support_agents.agents.tool_access import AGENT_TOOLS
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.app import build_server
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.mcp_server.tools.base import ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools

logger = logging.getLogger(__name__)
PINS_FILE = Path(__file__).parent / "tool_pins.json"


class ToolPinError(RuntimeError):
    """The server's tools differ from the agent's pinned definitions."""


def fingerprint(tools: Sequence[Tool]) -> str:
    """SHA-256 of the tools' names, descriptions and input schemas, sorted by name."""
    body = [
        {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
        for tool in sorted(tools, key=lambda tool: tool.name)
    ]
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def load_pins(path: Path = PINS_FILE) -> dict[str, str]:
    """Agent name -> pinned fingerprint."""
    data: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    return data


def agent_tools(agent: AgentName, listed: Sequence[Tool]) -> tuple[Tool, ...]:
    """The agent's tools from the server's list, in the agent's fixed order."""
    by_name = {tool.name: tool for tool in listed}
    missing = [name for name in AGENT_TOOLS[agent] if name not in by_name]
    if missing:
        raise ToolPinError(f"{agent.value}: the server doesn't list {', '.join(missing)}")
    return tuple(by_name[name] for name in AGENT_TOOLS[agent])


def verify(agent: AgentName, tools: Sequence[Tool], pins: Mapping[str, str]) -> None:
    """Raise `ToolPinError`, and log a security event, unless the tools match the pin."""
    actual = fingerprint(tools)
    expected = pins.get(agent.value)
    if actual != expected:
        logger.error(
            "tool definitions changed; refusing to start the agent",
            extra={"event": "security.tool_pin_mismatch", "agent": agent.value},
        )
        raise ToolPinError(f"{agent.value}: tool definitions don't match the pinned hash")


def pins_from(listed: Sequence[Tool]) -> dict[str, str]:
    """Fresh pins for every agent from a server's tool list."""
    return {agent.value: fingerprint(agent_tools(agent, listed)) for agent in AgentName}


async def server_tools() -> list[Tool]:
    """The tools the MCP server lists, built in process (no database is touched)."""

    def no_database() -> Any:
        raise RuntimeError("listing tools needs no database")

    deps = ToolDeps(
        connect=no_database,
        sink=lambda _record: None,
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    server = build_server([*build_read_tools(deps), *build_write_tools(deps)])
    return await server.list_tools()


def main(argv: Sequence[str] | None = None) -> int:
    """Check the pins against the server, or `--write` new ones."""
    parser = argparse.ArgumentParser(prog="python -m relay_support_agents.agents.pinning")
    parser.add_argument("--write", action="store_true", help="regenerate tool_pins.json")
    args = parser.parse_args(argv)
    pins = pins_from(asyncio.run(server_tools()))
    if args.write:
        PINS_FILE.write_text(json.dumps(pins, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    return 0 if pins == load_pins() else 1


if __name__ == "__main__":
    raise SystemExit(main())
