"""The numbers behind the CloudWatch alarms (#47, design §13), logged as one record.

A scheduled ECS task runs this every 5 minutes as the API's database role
(`python -m relay_support_agents.observability.alarm_metrics`; locally `make alarm-metrics`).
The record uses CloudWatch's embedded metric format (EMF), so CloudWatch turns its fields
into metrics with no SDK call and no AWS permission:

- `OldestPendingApprovalMinutes`: how long the oldest pending approval has waited;
- `ToolCalls` and `ToolErrors`: MCP tool calls in the last 5 minutes, and how many failed,
  as the ops dashboard counts them;
- `SecurityEventsTotal`: handoffs the handoff guard refused plus conversations the input
  guard flagged as a likely prompt injection, so far. The alarm fires when it grows;
- `DailySpendPercentOfCap`: today's model spend (UTC) as a share of `DAILY_BUDGET_USD`.

MCP requests refused for a bad token or scope come from the MCP server's own log instead.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg

from relay_support_agents.api.ops import NOT_ERRORS, TOOL_CALLS
from relay_support_agents.config import Settings
from relay_support_agents.domain.switches import read_switches
from relay_support_agents.observability.logging import configure_logging, get_logger

NAMESPACE = "RelaySupportAgents"
WINDOW = timedelta(minutes=5)

OLDEST_PENDING = """
SELECT coalesce(extract(epoch FROM %s - min(created_at)), 0) AS seconds
FROM approvals WHERE status = 'pending'
"""
SECURITY_EVENTS = """
SELECT (SELECT count(*) FROM handoffs WHERE result = 'rejected')
     + (SELECT count(*) FROM conversations WHERE 'injection_suspected' = ANY(risk_flags))
"""

logger = get_logger(__name__)


@dataclass(frozen=True)
class AlarmNumbers:
    oldest_pending_approval_minutes: float
    tool_calls: int
    tool_errors: int
    security_events_total: int
    daily_spend_percent_of_cap: float


def one_row(conn: psycopg.Connection, query: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...]:
    """The single row an aggregate query returns."""
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise RuntimeError("an aggregate query returned no row")
    return tuple(row)


def read_numbers(
    conn: psycopg.Connection, now: datetime, daily_budget_usd: Decimal
) -> AlarmNumbers:
    """The alarm numbers as of `now`, read with the API's database role."""
    [seconds] = one_row(conn, OLDEST_PENDING, (now,))
    [calls, errors] = one_row(conn, TOOL_CALLS, (list(NOT_ERRORS), now - WINDOW))
    [security] = one_row(conn, SECURITY_EVENTS)
    spent = read_switches(conn, now.date()).spent_today_usd
    return AlarmNumbers(
        oldest_pending_approval_minutes=round(float(seconds) / 60, 1),
        tool_calls=int(calls),
        tool_errors=int(errors),
        security_events_total=int(security),
        daily_spend_percent_of_cap=round(float(spent / daily_budget_usd * 100), 1),
    )


def emf_record(numbers: AlarmNumbers, now: datetime) -> dict[str, Any]:
    """The `extra` fields of one log record in CloudWatch's embedded metric format."""
    values = {
        "OldestPendingApprovalMinutes": (numbers.oldest_pending_approval_minutes, "None"),
        "ToolCalls": (numbers.tool_calls, "Count"),
        "ToolErrors": (numbers.tool_errors, "Count"),
        "SecurityEventsTotal": (numbers.security_events_total, "Count"),
        "DailySpendPercentOfCap": (numbers.daily_spend_percent_of_cap, "Percent"),
    }
    return {
        "_aws": {
            "Timestamp": int(now.timestamp() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": NAMESPACE,
                    "Dimensions": [[]],
                    "Metrics": [{"Name": name, "Unit": unit} for name, (_, unit) in values.items()],
                }
            ],
        },
        **{name: value for name, (value, _) in values.items()},
    }


def main() -> None:
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]
    now = datetime.now(UTC)
    with psycopg.connect(str(settings.database_url), autocommit=True) as conn:
        numbers = read_numbers(conn, now, settings.daily_budget_usd)
    logger.info("alarm metrics", extra=emf_record(numbers, now))


if __name__ == "__main__":
    main()
