"""An in-process MCP app whose tools never touch a database, for agent-side tests."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from relay_support_agents.agents.mcp_client import (
    AgentMcpClient,
    McpEndpoint,
    Session,
    open_agent_client,
    sole_error,
)
from relay_support_agents.agents.tokens import AgentTokens
from relay_support_agents.domain.audit import AuditEntry
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.app import build_app, build_server, transport_security
from relay_support_agents.mcp_server.auth import AgentName, TokenVerifier
from relay_support_agents.mcp_server.keys import generate_key_pair
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.tools.base import StrictTool, ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools

PRIVATE_PEM, PUBLIC_PEM = generate_key_pair()
KEY = SecretStr(PRIVATE_PEM)
SESSION = Session("C-101", "CV-1")
MCP_URL = "http://localhost/mcp"
OpenClient = Callable[..., AbstractAsyncContextManager[AgentMcpClient]]


def no_database() -> Any:
    raise AssertionError("this test must not reach the database")


def all_tools(audit: list[AuditEntry]) -> list[StrictTool]:
    deps = ToolDeps(
        connect=no_database,
        sink=audit.append,
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    return [*build_read_tools(deps), *build_write_tools(deps)]


def asgi_app(tools: Sequence[StrictTool]) -> tuple[Any, Any]:
    server = build_server(tools)
    app = build_app(
        server,
        verifier=TokenVerifier(PUBLIC_PEM),
        limiter=RateLimiter(limit=100),
        security=transport_security((), 8001),
    )
    return server, app


@pytest.fixture
def audit() -> list[AuditEntry]:
    return []


@pytest.fixture
def open_client(audit: list[AuditEntry]) -> OpenClient:
    """Open an agent's client against the in-process app, optionally with other tools."""

    @asynccontextmanager
    async def opener(
        agent: AgentName, tools: Sequence[StrictTool] | None = None
    ) -> AsyncIterator[AgentMcpClient]:
        server, app = asgi_app(all_tools(audit) if tools is None else tools)
        endpoint = McpEndpoint(MCP_URL, httpx2.ASGITransport(app=app))
        try:
            async with (
                server.session_manager.run(),
                open_agent_client(agent, SESSION, AgentTokens(KEY), endpoint) as client,
            ):
                yield client
        except BaseExceptionGroup as group:  # the in-process server's own task group
            raise sole_error(group) from None

    return opener
