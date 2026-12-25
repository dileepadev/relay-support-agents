"""The ops dashboard's numbers and the audit view's reads, as the API's database role (#45).

Every number comes from tables the API can already read: conversations (with their cost and
risk flags), tickets, approvals, handoffs and the audit log. Nothing here writes.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import psycopg

from relay_support_agents.api.store import rows
from relay_support_agents.domain.audit import read_chain, verify_chain

# Tool results that are answers, not failures: a policy "no" or a step that needs a person.
NOT_ERRORS = ("OK", "POLICY_DENIED", "ESCALATE", "NEEDS_APPROVAL", "NEEDS_SECURE_INPUT")
AUDIT_LIMIT = 500

CONVERSATIONS = """
SELECT count(*) AS conversations,
       count(*) FILTER (WHERE t.conversation_id IS NULL AND a.conversation_id IS NULL)
         AS contained,
       count(*) FILTER (WHERE t.conversation_id IS NOT NULL) AS escalated,
       count(*) FILTER (WHERE a.conversation_id IS NOT NULL) AS needed_approval,
       coalesce(avg(c.cost_usd), 0) AS cost_per_conversation_usd,
       coalesce(sum(c.cost_usd), 0) AS cost_usd
FROM conversations c
LEFT JOIN (SELECT DISTINCT conversation_id FROM tickets) t ON t.conversation_id = c.id
LEFT JOIN (SELECT DISTINCT conversation_id FROM approvals) a ON a.conversation_id = c.id
WHERE c.started_at >= %s
"""
APPROVALS = """
SELECT count(*) FILTER (WHERE status IN ('approved', 'used')) AS approved,
       count(*) FILTER (WHERE status = 'rejected') AS rejected,
       count(*) FILTER (WHERE status = 'pending') AS pending,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM decided_at - created_at))
         FILTER (WHERE decided_at IS NOT NULL) AS median_wait_seconds,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM decided_at - created_at))
         FILTER (WHERE decided_at IS NOT NULL) AS p90_wait_seconds
FROM approvals WHERE created_at >= %s
"""
# MCP tool calls are audited as `agent:<name>`; handoffs (`handoff.<contract>`) are not tools.
TOOL_CALLS = """
SELECT count(*) AS calls, count(*) FILTER (WHERE result_code <> ALL(%s)) AS errors
FROM audit_log WHERE actor_type = 'agent' AND actor_id LIKE 'agent:%%' AND ts >= %s
"""
TOOL_ERRORS = """
SELECT result_code AS code, count(*) AS count
FROM audit_log
WHERE actor_type = 'agent' AND actor_id LIKE 'agent:%%' AND ts >= %s AND result_code <> ALL(%s)
GROUP BY result_code ORDER BY count(*) DESC, result_code
"""
HANDOFF_REJECTIONS = """
SELECT coalesce(reject_reason, 'unknown') AS reason, count(*) AS count
FROM handoffs WHERE result = 'rejected' AND created_at >= %s
GROUP BY 1 ORDER BY count(*) DESC, 1
"""
RISK_FLAGS = """
SELECT flag, count(*) AS count
FROM conversations c CROSS JOIN LATERAL unnest(c.risk_flags) AS flag
WHERE c.started_at >= %s
GROUP BY flag ORDER BY count(*) DESC, flag
"""
AUDIT_SEARCH = """
SELECT * FROM (
  SELECT id, ts, actor_type, actor_id, conversation_id, action, result_code, policy_version,
         row_hash
  FROM audit_log
  WHERE (%(conversation)s::text IS NULL OR conversation_id = %(conversation)s)
    AND (%(customer)s::text IS NULL OR conversation_id IN
         (SELECT id FROM conversations WHERE customer_id = %(customer)s))
    AND (%(tool)s::text IS NULL OR action = %(tool)s)
  ORDER BY id DESC LIMIT %(limit)s
) newest ORDER BY id
"""


def rate(part: int, whole: int) -> float | None:
    """A share rounded to 3 places; None when there is nothing to divide by."""
    return round(part / whole, 3) if whole else None


def conversation_numbers(conn: psycopg.Connection, since: datetime) -> dict[str, Any]:
    [row] = rows(conn, CONVERSATIONS, (since,))
    total = row["conversations"]
    return {
        "conversations": total,
        "containment_rate": rate(row["contained"], total),
        "escalation_rate": rate(row["escalated"], total),
        "approval_rate": rate(row["needed_approval"], total),
        "cost_per_conversation_usd": str(round(Decimal(row["cost_per_conversation_usd"]), 4)),
        "cost_usd": str(round(Decimal(row["cost_usd"]), 4)),
    }


def approval_numbers(conn: psycopg.Connection, since: datetime) -> dict[str, Any]:
    [row] = rows(conn, APPROVALS, (since,))
    decided = row["approved"] + row["rejected"]

    def minutes(seconds: float | None) -> float | None:
        return None if seconds is None else round(float(seconds) / 60, 1)

    return {
        "approved": row["approved"],
        "rejected": row["rejected"],
        "pending": row["pending"],
        "approved_share": rate(row["approved"], decided),
        "queue_minutes_median": minutes(row["median_wait_seconds"]),
        "queue_minutes_p90": minutes(row["p90_wait_seconds"]),
    }


def tool_numbers(conn: psycopg.Connection, since: datetime) -> dict[str, Any]:
    codes = list(NOT_ERRORS)
    [row] = rows(conn, TOOL_CALLS, (codes, since))
    return {
        "calls": row["calls"],
        "error_rate": rate(row["errors"], row["calls"]),
        "errors_by_code": rows(conn, TOOL_ERRORS, (since, codes)),
    }


def guard_numbers(conn: psycopg.Connection, since: datetime) -> dict[str, Any]:
    """Handoffs the handoff guard refused, and conversations the input guard flagged."""
    return {
        "handoff_rejections": rows(conn, HANDOFF_REJECTIONS, (since,)),
        "risk_flags": rows(conn, RISK_FLAGS, (since,)),
    }


def metrics(conn: psycopg.Connection, since: datetime) -> dict[str, Any]:
    """Everything on the ops dashboard for conversations started since `since`."""
    return {
        **conversation_numbers(conn, since),
        "approvals": approval_numbers(conn, since),
        "tools": tool_numbers(conn, since),
        "guards": guard_numbers(conn, since),
    }


@dataclass(frozen=True)
class AuditFilter:
    """Any of conversation, customer and tool; none means the newest entries."""

    conversation_id: str | None = None
    customer_id: str | None = None
    tool: str | None = None
    limit: int = AUDIT_LIMIT


def audit_search(conn: psycopg.Connection, wanted: AuditFilter) -> list[dict[str, Any]]:
    params = {
        "conversation": wanted.conversation_id,
        "customer": wanted.customer_id,
        "tool": wanted.tool,
        "limit": wanted.limit,
    }
    return rows(conn, AUDIT_SEARCH, params)


def verify_audit(conn: psycopg.Connection) -> dict[str, Any]:
    """Recompute every row's hash; the first broken row, if any (`make verify-audit`)."""
    check = verify_chain(read_chain(conn))
    return {
        "ok": check.ok,
        "rows_checked": check.rows_checked,
        "first_broken_id": check.first_broken_id,
        "problem": check.problem,
    }
