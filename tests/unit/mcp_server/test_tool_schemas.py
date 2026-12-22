"""No tool schema accepts an argument that identifies a customer (R11, AGENTS.md)."""

from typing import Any

import pytest

from relay_support_agents.mcp_server.app import build_server

FORBIDDEN = ("customer", "user", "email", "phone", "account")


def identifying_arguments(schema: dict[str, Any]) -> list[str]:
    """Property names, at any depth, that look like a customer identifier."""
    found: list[str] = []
    for name, sub in schema.get("properties", {}).items():
        if any(word in name.lower() for word in FORBIDDEN):
            found.append(name)
        if isinstance(sub, dict):
            found += identifying_arguments(sub)
    return found


@pytest.mark.anyio
async def test_no_tool_takes_a_customer_identifier() -> None:
    tools = await build_server().list_tools()

    for tool in tools:
        assert identifying_arguments(tool.input_schema) == [], tool.name


def test_the_check_catches_nested_identifiers() -> None:
    schema = {"properties": {"filter": {"properties": {"customer_id": {"type": "string"}}}}}

    assert identifying_arguments(schema) == ["customer_id"]
