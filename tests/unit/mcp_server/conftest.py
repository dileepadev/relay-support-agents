"""Tools built with dependencies that never touch a database."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
import pytest

from relay_support_agents.domain.audit import AuditEntry
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.mcp_server.tools.base import StrictTool, ToolDeps
from relay_support_agents.mcp_server.tools.read import build_read_tools
from relay_support_agents.mcp_server.tools.write import build_write_tools

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


@contextmanager
def no_database() -> Iterator[psycopg.Connection]:
    raise AssertionError("this test must not reach the database")
    yield  # pragma: no cover


@pytest.fixture
def audit() -> list[AuditEntry]:
    return []


@pytest.fixture
def read_tools(audit: list[AuditEntry]) -> dict[str, StrictTool]:
    deps = ToolDeps(connect=no_database, sink=audit.append, policy=load_policy(), clock=lambda: NOW)
    return {tool.name: tool for tool in build_read_tools(deps)}


@pytest.fixture
def write_tools(audit: list[AuditEntry]) -> dict[str, StrictTool]:
    deps = ToolDeps(connect=no_database, sink=audit.append, policy=load_policy(), clock=lambda: NOW)
    return {tool.name: tool for tool in build_write_tools(deps)}
