"""What every write service shares: the kill switch, ID allocation, the conversation check,
and turning a policy decision into a tool outcome."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg

from relay_support_agents.domain.policy import ApprovalLifetimes, Decision, PolicyConfig, Route
from relay_support_agents.mcp_server.auth import Identity
from relay_support_agents.mcp_server.tool_audit import ToolOutcome

OK = "OK"
NOT_FOUND = "NOT_FOUND"
POLICY_DENIED = "POLICY_DENIED"
ESCALATE = "ESCALATE"
NEEDS_APPROVAL = "NEEDS_APPROVAL"
NEEDS_SECURE_INPUT = "NEEDS_SECURE_INPUT"
WRITE_TOOLS_DISABLED = "WRITE_TOOLS_DISABLED"
INVALID_ARGUMENT = "INVALID_ARGUMENT"

ROUTE_CODES = {Route.DENY: POLICY_DENIED, Route.ESCALATE: ESCALATE}
SEQUENCES = {
    "RF": "refund_ids",
    "AP": "approval_ids",
    "SC": "store_credit_ids",
    "TK": "ticket_ids",
    "A": "address_ids",
}


@dataclass(frozen=True)
class WriteContext:
    """One write call: its transaction's connection, the caller, the time and the policy."""

    conn: psycopg.Connection
    identity: Identity
    now: datetime
    policy: PolicyConfig

    @property
    def lifetimes(self) -> ApprovalLifetimes:
        """The approval lifetimes; the write tools refuse a policy without them."""
        if self.policy.approvals is None:
            raise RuntimeError("the policy has no approval lifetimes (needs 2026-12-22 or later)")
        return self.policy.approvals


WRITES_ENABLED = "SELECT enabled FROM feature_flags WHERE name = 'write_tools_enabled'"
CONVERSATION = "SELECT 1 FROM conversations WHERE id = %s AND customer_id = %s"
RISK_FLAGGED = (
    "SELECT 'injection_suspected' = ANY(risk_flags) FROM conversations"
    " WHERE id = %s AND customer_id = %s"
)


def writes_enabled(conn: psycopg.Connection) -> bool:
    """The write-tools kill switch (FR9). A missing flag counts as off."""
    row = conn.execute(WRITES_ENABLED).fetchone()
    return bool(row and row[0])


def next_id(conn: psycopg.Connection, prefix: str) -> str:
    """A new ID such as `RF-100000` from the prefix's sequence."""
    row = conn.execute("SELECT nextval(%s)", (SEQUENCES[prefix],)).fetchone()
    if row is None:
        raise RuntimeError("nextval returned no row")
    return f"{prefix}-{row[0]}"


def conversation_is_customers(conn: psycopg.Connection, identity: Identity) -> bool:
    """True if the token's conversation exists and belongs to the token's customer."""
    params = (identity.conversation_id, identity.customer_id)
    return conn.execute(CONVERSATION, params).fetchone() is not None


def conversation_risk_flagged(conn: psycopg.Connection, identity: Identity) -> bool:
    """True if the input guard flagged this conversation; money then needs a human (§8.5)."""
    row = conn.execute(RISK_FLAGGED, (identity.conversation_id, identity.customer_id)).fetchone()
    return bool(row and row[0])


def lock(conn: psycopg.Connection, name: str) -> None:
    """A transaction-scoped advisory lock, so concurrent calls on `name` run one at a time."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (name,))


def decision_data(decision: Decision) -> dict[str, Any]:
    """A policy decision as tool data."""
    return {
        "route": decision.route.value,
        "rule_ids": list(decision.rule_ids),
        "reason_code": decision.reason_code.value,
        "reason": decision.reason,
        "policy_version": decision.policy_version,
    }


def refused(decision: Decision, subject: str) -> ToolOutcome:
    """`POLICY_DENIED` or `ESCALATE` for a decision whose route is deny or escalate."""
    code = ROUTE_CODES[decision.route]
    return ToolOutcome(
        code=code,
        data=decision_data(decision),
        policy_version=decision.policy_version,
        summary=f"{subject}: {decision.route.value} ({', '.join(decision.rule_ids)}). "
        f"{decision.reason}",
    )


def not_found(what: str) -> ToolOutcome:
    """The same `NOT_FOUND` for missing and not-owned (R11)."""
    return ToolOutcome(code=NOT_FOUND, summary=f"No {what} on this account.")
