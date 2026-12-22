"""One MCP client per agent (design §8.3, §8.4).

The client signs a fresh token for the agent on every request, loads only the agent's tools
(`AGENT_TOOLS`) and checks them against the pinned hash before the agent may start. Calling a
tool the agent doesn't own fails here, and the MCP server would refuse it anyway (scopes).
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult, TextContent, Tool

from relay_support_agents.agents.pinning import agent_tools, load_pins, verify
from relay_support_agents.agents.tokens import AgentTokens
from relay_support_agents.mcp_server.auth import AgentName

PROTOCOL_MODE = "2026-07-28"


class ToolNotAllowedError(RuntimeError):
    """The agent asked for a tool it doesn't load."""


@dataclass(frozen=True)
class ToolReply:
    """A tool result as an agent reads it: the code, the JSON text and the parsed data."""

    code: str
    text: str
    is_error: bool
    data: Mapping[str, Any]


def reply_from(result: CallToolResult) -> ToolReply:
    """The code and JSON from the server's [summary, JSON] content."""
    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    body = texts[-1] if texts else "{}"
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    code = str(data.get("code", "UNKNOWN"))
    return ToolReply(code=code, text=body, is_error=bool(result.is_error), data=data)


@dataclass(frozen=True)
class Session:
    """Whose conversation the agent works in, from the authenticated session."""

    customer_id: str
    conversation_id: str


def signer(
    tokens: AgentTokens, agent: AgentName, session: Session
) -> Callable[[httpx2.Request], Awaitable[None]]:
    """A request hook that attaches a freshly minted token for this agent."""

    async def sign(request: httpx2.Request) -> None:
        token = tokens.mint(agent, session.customer_id, session.conversation_id)
        request.headers["Authorization"] = f"Bearer {token}"

    return sign


class AgentMcpClient:
    """The agent's pinned tools and a way to call them."""

    def __init__(self, agent: AgentName, client: Client, tools: tuple[Tool, ...]) -> None:
        self.agent = agent
        self.tools = tools
        self._client = client
        self._names = frozenset(tool.name for tool in tools)

    async def call(self, name: str, arguments: Mapping[str, Any]) -> ToolReply:
        """Call one of the agent's own tools."""
        if name not in self._names:
            raise ToolNotAllowedError(f"{self.agent.value} doesn't load {name}")
        return reply_from(await self._client.call_tool(name, dict(arguments)))


@dataclass(frozen=True)
class McpEndpoint:
    """Where the MCP server is; `transport` is set only to serve it in process (tests, evals)."""

    url: str
    transport: httpx2.AsyncBaseTransport | None = None


@asynccontextmanager
async def open_agent_client(
    agent: AgentName,
    session: Session,
    tokens: AgentTokens,
    endpoint: McpEndpoint,
    *,
    pins: Mapping[str, str] | None = None,
) -> AsyncIterator[AgentMcpClient]:
    """Connect, load the agent's tools and verify their pin; `ToolPinError` if it differs."""
    try:
        async with AsyncExitStack() as stack:
            http = httpx2.AsyncClient(
                transport=endpoint.transport,
                event_hooks={"request": [signer(tokens, agent, session)]},
            )
            await stack.enter_async_context(http)
            stream = streamable_http_client(endpoint.url, http_client=http)
            client = await stack.enter_async_context(Client(stream, mode=PROTOCOL_MODE))
            listed = (await client.list_tools()).tools
            tools = agent_tools(agent, listed)
            verify(agent, tools, load_pins() if pins is None else pins)
            yield AgentMcpClient(agent, client, tools)
    except BaseExceptionGroup as group:
        raise sole_error(group) from None


def sole_error(group: BaseExceptionGroup[BaseException]) -> BaseException:
    """The one error inside the SDK's task-group wrapping, or the group if there are several."""
    leaves: list[BaseException] = []
    pending: list[BaseException] = [group]
    while pending:
        error = pending.pop()
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
        else:
            leaves.append(error)
    return leaves[0] if len(leaves) == 1 else group
