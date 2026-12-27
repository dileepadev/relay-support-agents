"""Every request to the MCP server is authenticated, rate-limited, scope-checked and audited."""

from collections.abc import Iterator, MutableMapping
from datetime import UTC, datetime
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from starlette.testclient import TestClient
from starlette.types import Receive, Scope, Send

from relay_support_agents.domain.audit import AuditEntry, hash_args
from relay_support_agents.mcp_server.app import (
    AuthMiddleware,
    build_app,
    build_server,
    transport_security,
)
from relay_support_agents.mcp_server.auth import (
    AgentName,
    Identity,
    TokenVerifier,
)
from relay_support_agents.mcp_server.auth import Scope as McpScope
from relay_support_agents.mcp_server.dev_tokens import DevClaims, mint_dev_token
from relay_support_agents.mcp_server.keys import generate_key_pair
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.tool_audit import ToolAccess, ToolOutcome, run_tool

PRIVATE_PEM, PUBLIC_PEM = generate_key_pair()
KEY = SecretStr(PRIVATE_PEM)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}


def add_test_tools(server: MCPServer, audit: list[AuditEntry]) -> None:
    """Two tools that exist only in these tests, one per scope."""

    def whoami(identity: Identity) -> ToolOutcome:
        return ToolOutcome(code="OK", data={"customer_id": identity.customer_id})

    @server.tool()
    def read_probe(order_id: str) -> dict[str, Any]:
        """Test tool with a read scope."""
        args = {"order_id": order_id}
        outcome = run_tool(READ, args, whoami, sink=audit.append, now=NOW)
        return outcome.as_result()

    @server.tool()
    def write_probe(order_id: str) -> dict[str, Any]:
        """Test tool with a write scope."""
        args = {"order_id": order_id}
        outcome = run_tool(WRITE, args, whoami, sink=audit.append, now=NOW)
        return outcome.as_result()


SUPPORT = DevClaims("C-104", AgentName.SUPPORT, frozenset({McpScope.ORDERS_READ}))
READ = ToolAccess("read_probe", McpScope.ORDERS_READ)
WRITE = ToolAccess("write_probe", McpScope.ACTIONS_WRITE)


def support_token(now: datetime = NOW, key: SecretStr = KEY) -> str:
    return mint_dev_token(key, SUPPORT, now=now)


@pytest.fixture
def audit() -> list[AuditEntry]:
    return []


@pytest.fixture
def client(audit: list[AuditEntry]) -> Iterator[TestClient]:
    server = build_server()
    add_test_tools(server, audit)
    app = build_app(
        server,
        verifier=TokenVerifier(PUBLIC_PEM),
        limiter=RateLimiter(limit=3),
        security=transport_security((), 8001),
        clock=lambda: NOW,
    )
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def call(client: TestClient, tool: str, token: str | None, **headers: str) -> Any:
    sent = {
        "MCP-Protocol-Version": "2026-07-28",
        "Accept": "application/json, text/event-stream",
        "Mcp-Method": "tools/call",
        "Mcp-Name": tool,
        **headers,
    }
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": {"order_id": "HP-48213"}, "_meta": META},
    }
    return client.post("/mcp", json=body, headers=sent)


def structured(response: Any) -> dict[str, Any]:
    result: dict[str, Any] = response.json()["result"]["structuredContent"]
    return result


def test_a_valid_token_reaches_the_tool_as_its_customer(
    client: TestClient, audit: list[AuditEntry]
) -> None:
    response = call(client, "read_probe", support_token())

    assert response.status_code == 200
    assert structured(response) == {"code": "OK", "customer_id": "C-104"}
    assert [(e.actor_id, e.action, e.result_code) for e in audit] == [
        ("agent:support", "read_probe", "OK")
    ]
    assert audit[0].args_hash == hash_args({"order_id": "HP-48213"})


def test_a_missing_scope_is_refused_and_still_audited(
    client: TestClient, audit: list[AuditEntry]
) -> None:
    response = call(client, "write_probe", support_token())

    assert structured(response) == {"code": "SCOPE_DENIED"}
    assert [(e.action, e.result_code) for e in audit] == [("write_probe", "SCOPE_DENIED")]


@pytest.mark.parametrize(
    "token",
    [
        None,
        "not-a-token",
        support_token(now=datetime(2026, 12, 22, 11, 0, tzinfo=UTC)),
        support_token(key=SecretStr(generate_key_pair()[0])),
    ],
    ids=["no-token", "garbage", "expired", "bad-signature"],
)
def test_unauthenticated_requests_never_reach_a_tool(
    client: TestClient, audit: list[AuditEntry], token: str | None
) -> None:
    response = call(client, "read_probe", token)

    assert (response.status_code, response.json()) == (401, {"error": "UNAUTHENTICATED"})
    assert audit == []


def test_each_token_is_rate_limited(client: TestClient) -> None:
    token = support_token()

    statuses = [call(client, "read_probe", token).status_code for _ in range(4)]

    assert statuses == [200, 200, 200, 429]
    assert call(client, "read_probe", token).json() == {"error": "RATE_LIMITED"}


def test_foreign_origins_are_refused(client: TestClient) -> None:
    response = call(client, "read_probe", support_token(), Origin="https://evil.example")

    assert response.status_code == 403


def test_only_local_hosts_are_answered_by_default(client: TestClient) -> None:
    response = call(client, "read_probe", support_token(), Host="mcp.relay.internal:8001")

    assert response.status_code == 421


@pytest.mark.parametrize("host", ["mcp.relay.internal:8001", "mcp.relay.internal"])
def test_a_listed_host_is_answered(audit: list[AuditEntry], host: str) -> None:
    server = build_server()
    add_test_tools(server, audit)
    app = build_app(
        server,
        verifier=TokenVerifier(PUBLIC_PEM),
        limiter=RateLimiter(limit=3),
        security=transport_security((), 8001, ("mcp.relay.internal",)),
        clock=lambda: NOW,
    )
    with TestClient(app, base_url="http://localhost") as listed:
        response = call(listed, "read_probe", support_token(), Host=host)

    assert response.status_code == 200
    assert structured(response) == {"code": "OK", "customer_id": "C-104"}


@pytest.mark.anyio
async def test_the_token_is_removed_before_the_mcp_app_runs() -> None:
    seen: list[list[tuple[bytes, bytes]]] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["headers"])

    middleware = AuthMiddleware(
        inner, verifier=TokenVerifier(PUBLIC_PEM), limiter=RateLimiter(5), clock=lambda: NOW
    )
    headers = [(b"authorization", f"Bearer {support_token()}".encode()), (b"x-other", b"1")]

    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def send(_message: MutableMapping[str, Any]) -> None:
        return None

    await middleware({"type": "http", "headers": headers}, receive, send)

    assert seen == [[(b"x-other", b"1")]]
