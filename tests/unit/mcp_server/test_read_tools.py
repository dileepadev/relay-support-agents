"""Refusals that happen before any query: missing scope and malformed arguments.

Both are audited like every other call. The database-backed behaviour is tested against
Postgres in tests/integration/test_read_tools.py.
"""

import json
from typing import Any

import pytest
from mcp_types import CallToolResult, TextContent

from relay_support_agents.domain.audit import AuditEntry, hash_args
from relay_support_agents.mcp_server.auth import AgentName, Identity, Scope, identity_scope
from relay_support_agents.mcp_server.tools.base import StrictTool

HELP_ONLY = Identity("C-104", AgentName.SUPPORT, frozenset({Scope.HELP_READ}), "jti-1", "CV-1")
SUPPORT = Identity(
    "C-104",
    AgentName.SUPPORT,
    frozenset({Scope.ORDERS_READ, Scope.HELP_READ, Scope.ELIGIBILITY_READ}),
    "jti-2",
    "CV-1",
)


async def call(
    tool: StrictTool, arguments: dict[str, Any], identity: Identity = SUPPORT
) -> CallToolResult:
    with identity_scope(identity):
        result = await tool.run(arguments, None, convert_result=True)
    assert isinstance(result, CallToolResult)
    return result


def error_json(result: CallToolResult) -> str:
    assert result.is_error
    block = result.content[1]
    assert isinstance(block, TextContent)
    return block.text


@pytest.mark.anyio
async def test_the_scope_is_checked_before_the_arguments(
    read_tools: dict[str, StrictTool], audit: list[AuditEntry]
) -> None:
    result = await call(read_tools["get_order"], {"order_id": "bad"}, HELP_ONLY)

    assert error_json(result) == '{"code": "SCOPE_DENIED"}'
    assert [e.result_code for e in audit] == ["SCOPE_DENIED"]


@pytest.mark.anyio
async def test_a_tool_without_its_scope_is_refused_and_audited(
    read_tools: dict[str, StrictTool], audit: list[AuditEntry]
) -> None:
    result = await call(read_tools["get_order"], {"order_id": "HP-48213"}, HELP_ONLY)

    assert error_json(result) == '{"code": "SCOPE_DENIED"}'
    assert [(e.action, e.result_code, e.actor_id) for e in audit] == [
        ("get_order", "SCOPE_DENIED", "agent:support")
    ]
    assert audit[0].args_hash == hash_args({"order_id": "HP-48213"})


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "fields"),
    [
        ("get_order", {"order_id": "HP-1"}, ["order_id"]),
        ("get_order", {"order_id": "HP-48213", "customer_id": "C-105"}, ["customer_id"]),
        ("search_help_center", {"query": "x" * 201}, ["query"]),
        ("get_product_reviews", {"product_id": "P-213", "limit": 6}, ["limit"]),
        (
            "check_refund_eligibility",
            {"order_id": "HP-48213", "item_ids": [], "reason": "damaged"},
            ["item_ids"],
        ),
        (
            "check_refund_eligibility",
            {"order_id": "HP-48213", "item_ids": ["OI-9"], "reason": "because", "amount": -1},
            ["amount", "reason"],
        ),
    ],
)
async def test_malformed_arguments_are_refused_by_field_name(
    read_tools: dict[str, StrictTool],
    audit: list[AuditEntry],
    tool: str,
    arguments: dict[str, Any],
    fields: list[str],
) -> None:
    result = await call(read_tools[tool], arguments)

    assert json.loads(error_json(result)) == {"code": "INVALID_ARGUMENT", "fields": fields}
    assert [(e.action, e.result_code) for e in audit] == [(tool, "INVALID_ARGUMENT")]
