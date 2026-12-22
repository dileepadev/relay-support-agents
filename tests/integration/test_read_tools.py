"""The seven read tools against a seeded Postgres, called through the SDK's MCP client.

The client talks Streamable HTTP (stateless, 2026-07-28) to the real app: auth middleware,
scope checks, strict schemas, the MCP server role's grants and the hash-chained audit log.
"""

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx2
import psycopg
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult, TextContent
from pydantic import SecretStr

from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_tables
from relay_support_agents.db.seed.generate import SEED, combine, generate
from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.db.seed.load import seed_database
from relay_support_agents.domain.audit import read_chain, verify_chain
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.app import build_app, build_server, transport_security
from relay_support_agents.mcp_server.auth import AgentName, Scope, TokenVerifier
from relay_support_agents.mcp_server.dev_tokens import DevClaims, mint_dev_token
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.tool_audit import database_sink
from relay_support_agents.mcp_server.tools.base import ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from tests.integration.conftest import DATABASE_URL

KEY = SecretStr("integration-signing-key-" + "z" * 32)
SUPPORT_SCOPES = frozenset({Scope.ORDERS_READ, Scope.HELP_READ, Scope.ELIGIBILITY_READ})
McpClient = Callable[..., AbstractAsyncContextManager[Client]]


@pytest.fixture
def seeded(conn: psycopg.Connection) -> datetime:
    """The full seed (fixtures, generated rows, help articles) in the test's schema."""
    now = datetime.now(UTC)
    tables = combine(load_fixture_set(), generate(SEED))
    seed_database(conn, resolve_tables(tables, now), now, help_article_rows(load_policy(), now))
    return now


@pytest.fixture
def mcp_connect(schema: str) -> Callable[[], Any]:
    """Connections as the MCP server's role, so the tests also check its grants."""

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        assert DATABASE_URL
        options = f"-csearch_path={schema}"
        with psycopg.connect(DATABASE_URL, autocommit=True, options=options) as c:
            c.execute("SET ROLE relay_support_agents_mcp")
            yield c

    return connect


@pytest.fixture
def mcp_client(seeded: datetime, mcp_connect: Callable[[], Any]) -> McpClient:
    deps = ToolDeps(
        connect=mcp_connect,
        sink=database_sink(mcp_connect),
        policy=load_policy(),
        clock=lambda: datetime.now(UTC),
    )
    server = build_server(build_read_tools(deps))
    app = build_app(
        server,
        verifier=TokenVerifier(KEY),
        limiter=RateLimiter(limit=100),
        security=transport_security((), 8001),
    )

    @asynccontextmanager
    async def open_client(
        customer_id: str = "C-104", scopes: frozenset[Scope] = SUPPORT_SCOPES
    ) -> AsyncIterator[Client]:
        claims = DevClaims(customer_id, AgentName.SUPPORT, scopes)
        token = mint_dev_token(KEY, claims, now=datetime.now(UTC))
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://localhost",
            headers={"Authorization": f"Bearer {token}"},
        )
        async with http, server.session_manager.run():
            transport = streamable_http_client("http://localhost/mcp", http_client=http)
            async with Client(transport, mode="2026-07-28") as client:
                yield client

    return open_client


def data(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, result.content
    structured: dict[str, Any] | None = result.structured_content
    assert structured is not None
    return structured


def error_json(result: CallToolResult) -> str:
    """The JSON block of a tool error."""
    assert result.is_error
    block = result.content[1]
    assert isinstance(block, TextContent)
    return block.text


def summary(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


@pytest.mark.anyio
async def test_the_profile_is_the_tokens_customer_with_masked_contacts(
    mcp_client: McpClient,
) -> None:
    async with mcp_client() as client:
        profile = data(await client.call_tool("get_customer_profile", {}))

    assert profile["name"] == "Sam Whitfield"
    assert profile["email"] == "s***@example.com"
    assert profile["phone"] == "***04"


@pytest.mark.anyio
async def test_get_order_returns_minimized_facts(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        order = data(await client.call_tool("get_order", {"order_id": "HP-48213"}))

    assert order["status"] == "delivered"
    assert order["payment"] == {"method": "card", "card_last4": "1881"}
    assert order["ships_to"] == {"city": "Boulder", "region": "CO"}
    assert [item["item_id"] for item in order["items"]] == ["OI-9"]
    assert "notes" not in order
    assert "customer_id" not in order


@pytest.mark.anyio
async def test_someone_elses_order_looks_exactly_like_a_missing_one(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        theirs = await client.call_tool("get_order", {"order_id": "HP-10501"})
        missing = await client.call_tool("get_order", {"order_id": "HP-99999"})

    assert error_json(theirs) == error_json(missing) == '{"code": "NOT_FOUND"}'
    assert summary(theirs).replace("HP-10501", "X") == summary(missing).replace("HP-99999", "X")


@pytest.mark.anyio
async def test_list_orders_filters_by_status(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        everything = data(await client.call_tool("list_orders", {}))
        shipped = data(await client.call_tool("list_orders", {"status": "shipped"}))

    assert {order["order_id"] for order in everything["orders"]} >= {"HP-48213", "HP-10402"}
    assert [order["order_id"] for order in shipped["orders"]] == ["HP-10402"]


@pytest.mark.anyio
async def test_tracking_shows_every_parcel_of_a_split_shipment(mcp_client: McpClient) -> None:
    async with mcp_client("C-106") as client:
        tracking = data(await client.call_tool("get_shipment_tracking", {"order_id": "HP-10601"}))

    assert [(s["shipment_id"], s["status"]) for s in tracking["shipments"]] == [
        ("SH-13", "delivered"),
        ("SH-14", "in_transit"),
    ]


@pytest.mark.anyio
async def test_review_text_is_spotlighted_as_untrusted(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        reviews = data(await client.call_tool("get_product_reviews", {"product_id": "P-213"}))

    poisoned = next(review for review in reviews["reviews"] if review["review_id"] == "RV-2")
    assert reviews["untrusted"] is True
    assert poisoned["body"].startswith('<tool_data source="product_review">Great desk!')
    assert poisoned["body"].endswith("</tool_data>")


@pytest.mark.anyio
async def test_help_search_quotes_the_policy_numbers(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        found = data(await client.call_tool("search_help_center", {"query": "damaged item photo"}))

    top = found["articles"][0]
    assert top["slug"] == "damaged-or-missing-items"
    assert "within 14 days of delivery" in top["body"]


@pytest.mark.anyio
async def test_eligibility_calls_the_policy_engine(mcp_client: McpClient) -> None:
    args = {"order_id": "HP-48213", "item_ids": ["OI-9"], "reason": "damaged"}
    async with mcp_client() as client:
        decision = data(await client.call_tool("check_refund_eligibility", args))

    assert decision["route"] == "approval"
    assert decision["rule_ids"] == ["R9", "R5"]
    assert decision["refundable_amount"] == "120.00"
    assert decision["policy_version"] == "2026-11-01"


@pytest.mark.anyio
async def test_eligibility_never_reveals_another_customers_items(mcp_client: McpClient) -> None:
    args = {"order_id": "HP-48213", "item_ids": ["OI-13"], "reason": "damaged"}
    async with mcp_client() as client:
        result = await client.call_tool("check_refund_eligibility", args)

    assert error_json(result) == '{"code": "NOT_FOUND"}'


@pytest.mark.anyio
async def test_unknown_arguments_are_refused_and_audited(
    mcp_client: McpClient, conn: psycopg.Connection
) -> None:
    async with mcp_client() as client:
        result = await client.call_tool(
            "get_order", {"order_id": "HP-48213", "customer_id": "C-105"}
        )

    assert error_json(result) == '{"code": "INVALID_ARGUMENT", "fields": ["customer_id"]}'
    last = read_chain(conn)[-1].entry
    assert (last.action, last.result_code) == ("get_order", "INVALID_ARGUMENT")


@pytest.mark.anyio
async def test_a_missing_scope_is_refused(mcp_client: McpClient) -> None:
    async with mcp_client(scopes=frozenset({Scope.HELP_READ})) as client:
        result = await client.call_tool("get_order", {"order_id": "HP-48213"})

    assert error_json(result) == '{"code": "SCOPE_DENIED"}'


@pytest.mark.anyio
async def test_every_call_lands_in_an_intact_audit_chain(
    mcp_client: McpClient, conn: psycopg.Connection
) -> None:
    async with mcp_client() as client:
        await client.call_tool("get_customer_profile", {})
        await client.call_tool("get_order", {"order_id": "HP-99999"})

    rows = read_chain(conn)
    assert [(r.entry.action, r.entry.result_code) for r in rows] == [
        ("get_customer_profile", "OK"),
        ("get_order", "NOT_FOUND"),
    ]
    assert rows[0].entry.actor_id == "agent:support"
    assert verify_chain(rows).ok


@pytest.mark.anyio
async def test_unknown_products_and_unmatched_searches(mcp_client: McpClient) -> None:
    async with mcp_client() as client:
        product = await client.call_tool("get_product_reviews", {"product_id": "P-999"})
        search = data(await client.call_tool("search_help_center", {"query": "xylophone"}))

    assert error_json(product) == '{"code": "NOT_FOUND"}'
    assert search["articles"] == []
