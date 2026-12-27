"""`make mcp`: run the MCP server locally on the host and port in `MCP_URL`.

It serves the read and write tools against `DATABASE_URL`, verifies tokens with the agent
API's public key (`MCP_TOKEN_PUBLIC_KEY`; it never needs the private key) and writes every call
to the audit log.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import psycopg
import uvicorn
from starlette.types import ASGIApp

from relay_support_agents.config import Settings
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.app import build_app, build_server, transport_security
from relay_support_agents.mcp_server.auth import TokenVerifier
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.tool_audit import Connect, database_sink
from relay_support_agents.mcp_server.tools.base import ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools
from relay_support_agents.observability.logging import configure_logging

DEFAULT_PORT = 8001


def connector(database_url: str) -> Connect:
    """A new autocommit connection per tool call; the pool comes with the deployment (#40)."""

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        with psycopg.connect(database_url, autocommit=True) as conn:
            yield conn

    return connect


@dataclass(frozen=True)
class Served:
    """The app and the address it serves on."""

    app: ASGIApp
    host: str
    port: int


def build(settings: Settings) -> Served:
    """The app from the settings. It needs the public token key only, never the private one."""
    if settings.mcp_token_public_key is None:
        raise SystemExit("MCP_TOKEN_PUBLIC_KEY is not set (`make token-keys` makes a pair)")
    verifier = TokenVerifier(settings.mcp_token_public_key)
    url = urlsplit(settings.mcp_url)
    host, port = url.hostname or "127.0.0.1", url.port or DEFAULT_PORT
    connect = connector(str(settings.database_url))
    deps = ToolDeps(
        connect=connect,
        sink=database_sink(connect),
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    app = build_app(
        build_server([*build_read_tools(deps), *build_write_tools(deps)]),
        verifier=verifier,
        limiter=RateLimiter(settings.mcp_rate_limit_per_minute),
        security=transport_security(settings.mcp_allowed_origins, port, settings.mcp_allowed_hosts),
    )
    return Served(app, host, port)


def main() -> None:
    """Build the app from the settings and serve it with uvicorn."""
    configure_logging()
    served = build(Settings())  # type: ignore[call-arg]
    uvicorn.run(served.app, host=served.host, port=served.port, log_config=None)


if __name__ == "__main__":
    main()
