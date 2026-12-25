"""Kill switches and spend, as stored in the database (design §13, FR9, #45).

The switches are rows of `feature_flags`; a missing row counts as off, as the MCP server reads
it. Spend is added per turn to the conversation and to the day's total (UTC), which the daily
budget cap reads. Every switch change is in the audit log with the lead who made it.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

import psycopg

from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args


class Switch(StrEnum):
    """The kill switches: all agents, or only the write tools (the Actions agent)."""

    AGENT = "agent_enabled"
    WRITE_TOOLS = "write_tools_enabled"


@dataclass(frozen=True)
class SwitchState:
    """The switches and today's spend, as one read."""

    agent_enabled: bool
    write_tools_enabled: bool
    spent_today_usd: Decimal
    updated_by: str | None = None
    updated_at: datetime | None = None


FLAGS = "SELECT name, enabled, updated_by, updated_at FROM feature_flags ORDER BY updated_at"
SET_FLAG = """
INSERT INTO feature_flags (name, enabled, updated_by, updated_at) VALUES (%s, %s, %s, %s)
ON CONFLICT (name) DO UPDATE
SET enabled = EXCLUDED.enabled, updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at
"""
SPENT = "SELECT cost_usd FROM daily_spend WHERE day = %s"
ADD_DAY = """
INSERT INTO daily_spend (day, cost_usd, updated_at) VALUES (%s, %s, %s)
ON CONFLICT (day) DO UPDATE
SET cost_usd = daily_spend.cost_usd + EXCLUDED.cost_usd, updated_at = EXCLUDED.updated_at
"""
ADD_CONVERSATION = "UPDATE conversations SET cost_usd = cost_usd + %s WHERE id = %s"


def read_switches(conn: psycopg.Connection, today: date) -> SwitchState:
    """The switches (a missing one is off) and the day's spend so far."""
    rows = conn.execute(FLAGS).fetchall()
    enabled = {name: on for name, on, _, _ in rows}
    spent = conn.execute(SPENT, (today,)).fetchone()
    latest = rows[-1] if rows else None
    return SwitchState(
        agent_enabled=enabled.get(Switch.AGENT.value, False),
        write_tools_enabled=enabled.get(Switch.WRITE_TOOLS.value, False),
        spent_today_usd=spent[0] if spent else Decimal(0),
        updated_by=latest[2] if latest else None,
        updated_at=latest[3] if latest else None,
    )


def set_switch(
    conn: psycopg.Connection, switch: Switch, enabled: bool, staff: str, now: datetime
) -> None:
    """Flip one switch and record who did it, in one transaction."""
    actor = f"staff:{staff}"
    with conn.transaction():
        conn.execute(SET_FLAG, (switch.value, enabled, actor, now))
        append(
            conn,
            AuditEntry(
                ts=now,
                actor_type=ActorType.STAFF,
                actor_id=actor,
                action="kill_switch",
                args_hash=hash_args({"switch": switch.value, "enabled": enabled}),
                result_code=f"{switch.value}={'on' if enabled else 'off'}",
            ),
        )


def add_spend(conn: psycopg.Connection, conversation_id: str, cost: Decimal, now: datetime) -> None:
    """Add one turn's cost to its conversation and to the day's total."""
    if cost <= 0:
        return
    with conn.transaction():
        conn.execute(ADD_CONVERSATION, (cost, conversation_id))
        conn.execute(ADD_DAY, (now.date(), cost, now))
