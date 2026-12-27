"""`make api`: serve the agent API with uvicorn on API_URL (default port 8000)."""

import os
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from functools import partial
from urllib.parse import urlsplit

import psycopg
import uvicorn
from fastapi import FastAPI

from relay_support_agents.agents.checkpoint import open_checkpointer
from relay_support_agents.agents.mcp_client import McpEndpoint
from relay_support_agents.agents.orchestrator import build_graph
from relay_support_agents.agents.tokens import AgentTokens
from relay_support_agents.agents.wiring import GraphConfig
from relay_support_agents.api.admin import AdminDeps
from relay_support_agents.api.app import ApiDeps, build_api
from relay_support_agents.api.runtime import ModelSource, Runtime
from relay_support_agents.api.sessions import SessionTokens
from relay_support_agents.api.settings import ApiSettings
from relay_support_agents.api.switches import SwitchCache
from relay_support_agents.config import LlmMode, Settings, require_deployable
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.domain.switches import SwitchState, read_switches
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.llm.scripted import script_for
from relay_support_agents.observability.logging import configure_logging
from relay_support_agents.observability.tracing import configure_tracing

DEFAULT_URL = "http://127.0.0.1:8000"


@contextmanager
def connect(url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


def utc_now() -> datetime:
    return datetime.now(UTC)


def switch_cache(url: str) -> SwitchCache:
    """The switches and today's spend (UTC day), read at most every 10 s."""

    def read() -> SwitchState:
        with connect(url) as conn:
            return read_switches(conn, utc_now().date())

    return SwitchCache(read, utc_now)


def models(settings: Settings, api: ApiSettings) -> ModelSource:
    if settings.llm_mode is LlmMode.SCRIPTED:
        return ModelSource(None, partial(script_for, api.llm_scripts_dir))
    return ModelSource(build_llm_client(settings))


def lifespan_app(settings: Settings, api: ApiSettings) -> Callable[[], FastAPI]:
    """The app; the checkpointer's connection lives as long as the server."""
    url = str(settings.database_url)
    if settings.mcp_token_private_key is None:
        raise SystemExit("MCP_TOKEN_PRIVATE_KEY is not set (`make token-keys` makes a pair)")
    lifetimes = load_policy().approvals
    if lifetimes is None:
        raise SystemExit("the current policy has no approval lifetimes")
    tokens = AgentTokens(settings.mcp_token_private_key)

    def factory() -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            async with open_checkpointer(url) as saver:
                switches = switch_cache(url)
                runtime = Runtime(
                    graph=build_graph(saver),
                    config=GraphConfig.from_settings(settings),
                    endpoint=McpEndpoint(settings.mcp_url),
                    tokens=tokens,
                    connect=partial(connect, url),
                    models=models(settings, api),
                    switches=switches,
                    daily_budget_usd=settings.daily_budget_usd,
                )
                reset_url = api.demo_reset_database_url
                admin = AdminDeps(
                    connect=partial(connect, url),
                    switches=switches,
                    daily_budget_usd=settings.daily_budget_usd,
                    reset_database_url=str(reset_url) if reset_url else None,
                )
                deps = ApiDeps(
                    runtime=runtime,
                    sessions=SessionTokens(api.api_session_key, api.api_session_minutes),
                    api=api,
                    lifetimes=lifetimes,
                    lead_minutes=settings.approval_lead_minutes,
                    listen_url=url,
                    injection_threshold=settings.injection_score_threshold,
                    admin=admin,
                )
                app.mount("/", build_api(deps))
                yield

        return FastAPI(lifespan=lifespan, openapi_url=None)

    return factory


def main() -> None:
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]
    require_deployable(settings)
    api = ApiSettings()  # type: ignore[call-arg]
    address = urlsplit(os.environ.get("API_URL", DEFAULT_URL))
    app = lifespan_app(settings, api)()
    tracing = configure_tracing(settings, "relay-agent-api")  # off without an OTLP endpoint
    try:
        uvicorn.run(
            app, host=address.hostname or "127.0.0.1", port=address.port or 8000, log_config=None
        )
    finally:
        if tracing is not None:
            tracing.shutdown()  # sends the spans still queued


if __name__ == "__main__":
    main()
