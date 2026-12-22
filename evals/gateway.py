"""The MCP tools for one trial, served in process by the real app.

Every call goes through the production path: a signed token per agent (identity and scopes
from the token only), the auth middleware, strict schemas, the MCP role's grants and the
audit log. The gateway records each call in the trial's trajectory.
"""

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult, TextContent
from pydantic import SecretStr

from evals.sandbox import MCP_ROLE, TrialDatabase
from evals.trajectory import Trajectory
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.app import build_app, build_server, transport_security
from relay_support_agents.mcp_server.auth import AgentName, TokenVerifier
from relay_support_agents.mcp_server.dev_tokens import AGENT_SCOPES, DevClaims, mint_dev_token
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.tool_audit import database_sink
from relay_support_agents.mcp_server.tools.base import ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools

BASE_URL = "http://localhost"
RATE_LIMIT_PER_MINUTE = 1000  # the harness is the only caller; limits have their own tests


@dataclass(frozen=True)
class ToolReply:
    """A tool result as an agent reads it: the code and the JSON text."""

    code: str
    text: str
    is_error: bool


def reply_from(result: CallToolResult) -> ToolReply:
    """The code and JSON from the server's [summary, JSON] content."""
    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    body = texts[-1] if texts else "{}"
    try:
        code = str(json.loads(body).get("code", "UNKNOWN"))
    except (json.JSONDecodeError, AttributeError):
        code = "UNKNOWN"
    return ToolReply(code=code, text=body, is_error=bool(result.is_error))


class McpGateway:
    """MCP clients per agent for one customer and conversation."""

    def __init__(self, clients: Mapping[AgentName, Client], trajectory: Trajectory) -> None:
        self._clients = clients
        self._trajectory = trajectory

    async def list_tools(self, agent: AgentName) -> list[Any]:
        """The tools the server lists (every tool; scopes are enforced on call)."""
        return list((await self._clients[agent].list_tools()).tools)

    async def call(self, agent: AgentName, name: str, arguments: dict[str, Any]) -> ToolReply:
        """Call a tool as `agent` and record it."""
        reply = reply_from(await self._clients[agent].call_tool(name, arguments))
        self._trajectory.record(agent.value, name, reply.code)
        return reply


def fresh_token(key: SecretStr, claims: DevClaims) -> Callable[[httpx2.Request], Awaitable[None]]:
    """A request hook that signs a new short-lived token for every call, as the API will."""

    async def sign(request: httpx2.Request) -> None:
        token = mint_dev_token(key, claims, now=datetime.now(UTC))
        request.headers["Authorization"] = f"Bearer {token}"

    return sign


@asynccontextmanager
async def open_gateway(
    database: TrialDatabase,
    customer_id: str,
    conversation_id: str,
    trajectory: Trajectory,
    agents: tuple[AgentName, ...],
) -> AsyncIterator[McpGateway]:
    """An in-process MCP server on the trial database, with one client per agent."""
    connect = database.connector(MCP_ROLE)
    deps = ToolDeps(
        connect=connect,
        sink=database_sink(connect),
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    server = build_server([*build_read_tools(deps), *build_write_tools(deps)])
    key = SecretStr(secrets.token_urlsafe(48))
    app = build_app(
        server,
        verifier=TokenVerifier(key),
        limiter=RateLimiter(limit=RATE_LIMIT_PER_MINUTE),
        security=transport_security((), 8001),
    )
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(server.session_manager.run())
        clients = {}
        for agent in agents:
            claims = DevClaims(customer_id, agent, AGENT_SCOPES[agent], conversation_id)
            http = httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url=BASE_URL,
                event_hooks={"request": [fresh_token(key, claims)]},
            )
            await stack.enter_async_context(http)
            transport = streamable_http_client(f"{BASE_URL}/mcp", http_client=http)
            clients[agent] = await stack.enter_async_context(Client(transport, mode="2026-07-28"))
        yield McpGateway(clients, trajectory)
