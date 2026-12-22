"""Every tool has a strict schema, read-only annotations where it reads, a description that
says when to use it and when not to, and no argument that identifies a customer (R11)."""

from typing import Any

import pytest

from relay_support_agents.mcp_server.app import build_server
from relay_support_agents.mcp_server.tools.base import StrictTool

FORBIDDEN = ("customer", "user", "email", "phone", "account")
WRITE_TOOLS = {
    "request_refund",
    "cancel_order",
    "update_shipping_address",
    "issue_store_credit",
    "escalate_to_human",
}
READ_TOOLS = {
    "get_customer_profile",
    "list_orders",
    "get_order",
    "get_shipment_tracking",
    "get_product_reviews",
    "search_help_center",
    "check_refund_eligibility",
}


def identifying_arguments(schema: dict[str, Any]) -> list[str]:
    """Property names, at any depth, that look like a customer identifier."""
    found: list[str] = []
    for name, sub in schema.get("properties", {}).items():
        if any(word in name.lower() for word in FORBIDDEN):
            found.append(name)
        if isinstance(sub, dict):
            found += identifying_arguments(sub)
    return found


@pytest.fixture
def all_tools(
    read_tools: dict[str, StrictTool], write_tools: dict[str, StrictTool]
) -> dict[str, StrictTool]:
    return {**read_tools, **write_tools}


@pytest.mark.anyio
async def test_no_tool_takes_a_customer_identifier(all_tools: dict[str, StrictTool]) -> None:
    tools = await build_server(list(all_tools.values())).list_tools()

    assert {tool.name for tool in tools} == READ_TOOLS | WRITE_TOOLS
    for tool in tools:
        assert identifying_arguments(tool.input_schema) == [], tool.name


def test_the_check_catches_nested_identifiers() -> None:
    schema = {"properties": {"filter": {"properties": {"customer_id": {"type": "string"}}}}}

    assert identifying_arguments(schema) == ["customer_id"]


def test_every_schema_rejects_unknown_arguments(all_tools: dict[str, StrictTool]) -> None:
    for tool in all_tools.values():
        assert tool.parameters["additionalProperties"] is False, tool.name


def test_read_tools_are_annotated_read_only_and_closed_world(
    read_tools: dict[str, StrictTool],
) -> None:
    for tool in read_tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.open_world_hint is False, tool.name


def test_descriptions_say_when_to_use_and_when_not_to(all_tools: dict[str, StrictTool]) -> None:
    for tool in all_tools.values():
        assert "Use " in tool.description, tool.name
        assert "Don't use" in tool.description, tool.name


def test_write_tools_are_idempotent_and_need_a_key(write_tools: dict[str, StrictTool]) -> None:
    for tool in write_tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False, tool.name
        assert tool.annotations.idempotent_hint is True, tool.name
        assert "idempotency_key" in tool.parameters["required"], tool.name


def test_only_the_ticket_tool_is_not_destructive(write_tools: dict[str, StrictTool]) -> None:
    destructive = {
        name
        for name, tool in write_tools.items()
        if tool.annotations and tool.annotations.destructive_hint
    }

    assert destructive == WRITE_TOOLS - {"escalate_to_human"}


def test_only_actions_write_moves_money(write_tools: dict[str, StrictTool]) -> None:
    scopes = {name: tool.access.scope.value for name, tool in write_tools.items()}

    assert scopes == {
        "request_refund": "actions:write",
        "cancel_order": "actions:write",
        "update_shipping_address": "actions:write",
        "issue_store_credit": "actions:write",
        "escalate_to_human": "tickets:write",
    }
