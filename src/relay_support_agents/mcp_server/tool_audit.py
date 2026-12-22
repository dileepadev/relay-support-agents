"""Run a tool call with the scope check and the audit record that every call needs.

Each tool (#15, #16) calls `run_tool`: it reads the verified identity, checks the tool's
scope, runs the handler and writes one audit record with the tool name, the hash of the
arguments and the result code, whether the call succeeded or was refused.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from relay_support_agents.domain.audit import ActorType, AuditEntry, hash_args
from relay_support_agents.mcp_server.auth import Identity, Scope, ScopeDeniedError, current_identity

AuditSink = Callable[[AuditEntry], None]


@dataclass(frozen=True)
class ToolOutcome:
    """A tool's result: an error code or `OK`, the structured data, and the policy version."""

    code: str
    data: Mapping[str, Any] = field(default_factory=dict)
    policy_version: str | None = None

    def as_result(self) -> dict[str, Any]:
        """The JSON the tool returns."""
        return {"code": self.code, **self.data}


@dataclass(frozen=True)
class ToolAccess:
    """A tool's name, as audited, and the scope it needs."""

    action: str
    scope: Scope


def run_tool(
    tool: ToolAccess,
    args: Mapping[str, Any],
    handler: Callable[[Identity], ToolOutcome],
    *,
    sink: AuditSink,
    now: datetime,
) -> ToolOutcome:
    """Check the scope, run the handler as the token's customer, and audit the call."""
    identity = current_identity()
    try:
        identity.require_scope(tool.scope)
        outcome = handler(identity)
    except ScopeDeniedError as error:
        outcome = ToolOutcome(code=error.code)
    sink(
        AuditEntry(
            ts=now,
            actor_type=ActorType.AGENT,
            actor_id=f"agent:{identity.agent}",
            action=tool.action,
            args_hash=hash_args(args),
            result_code=outcome.code,
            policy_version=outcome.policy_version,
        )
    )
    return outcome
