"""The MCP server skeleton: Streamable HTTP, stateless core (MCP 2026-07-28), token auth.

`build_app` wraps the SDK's Streamable HTTP app in `AuthMiddleware`, which on every HTTP
request verifies the bearer token, applies the per-token rate limit and makes the identity
current for the tool code. The token itself is removed from the request before the SDK
sees it, so nothing downstream can read or forward it. The SDK's transport security checks
the `Origin` and `Host` headers. The tools are in `tools/` (read tools #15, write tools #16).
"""

import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools.base import Tool
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from relay_support_agents.mcp_server.auth import (
    AuthError,
    TokenVerifier,
    bearer_token,
    identity_scope,
)
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.observability.logging import get_logger

SERVER_NAME = "relay-support-agents"
MCP_PATH = "/mcp"
LOCAL_HOSTS = ("127.0.0.1", "localhost")

logger = get_logger(__name__)
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The current time, timezone-aware."""
    return datetime.now(UTC)


def build_server(tools: Sequence[Tool] = ()) -> MCPServer:
    """The MCP server with the given customer-facing tools."""
    return MCPServer(
        SERVER_NAME, instructions="Harbor & Pine customer support tools.", tools=list(tools)
    )


class AuthMiddleware:
    """Verifies the token and rate-limits every HTTP request before the MCP app runs."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        verifier: TokenVerifier,
        limiter: RateLimiter,
        clock: Clock = utc_now,
    ) -> None:
        self._app = app
        self._verifier = verifier
        self._limiter = limiter
        self._clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        now = self._clock()
        try:
            identity = self._verifier.verify(
                bearer_token(headers.get(b"authorization", b"").decode("latin-1")), now
            )
        except AuthError as error:
            logger.warning("mcp request refused", extra={"code": error.code, "detail": str(error)})
            await respond(send, 401, error.code)
            return
        if not self._limiter.allow(identity.token_id, now):
            logger.warning("mcp rate limited", extra={"agent": identity.agent})
            await respond(send, 429, "RATE_LIMITED")
            return
        stripped = [(k, v) for k, v in scope["headers"] if k != b"authorization"]
        with identity_scope(identity):
            await self._app({**scope, "headers": stripped}, receive, send)


async def respond(send: Send, status: int, code: str) -> None:
    """A JSON error body with only the error code."""
    body = json.dumps({"error": code}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


def transport_security(
    allowed_origins: tuple[str, ...], port: int, extra_hosts: tuple[str, ...] = ()
) -> TransportSecuritySettings:
    """Local hosts plus `extra_hosts` (such as an internal service name), with and without
    the port, and only the listed browser origins (none by default)."""
    hosts = (*LOCAL_HOSTS, *extra_hosts)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[*hosts, *(f"{host}:{port}" for host in hosts)],
        allowed_origins=list(allowed_origins),
    )


def build_app(
    server: MCPServer,
    *,
    verifier: TokenVerifier,
    limiter: RateLimiter,
    security: TransportSecuritySettings,
    clock: Clock = utc_now,
) -> ASGIApp:
    """The ASGI app: auth middleware around the SDK's stateless Streamable HTTP app."""
    inner = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        transport_security=security,
    )
    return AuthMiddleware(inner, verifier=verifier, limiter=limiter, clock=clock)
