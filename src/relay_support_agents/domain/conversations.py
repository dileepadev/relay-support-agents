"""Conversation records the API writes: risk flags (design §8.5)."""

import psycopg

from relay_support_agents.agents.contracts import RiskFlag

ADD_FLAG = """
UPDATE conversations
SET risk_flags = CASE WHEN %(flag)s = ANY(risk_flags) THEN risk_flags
                      ELSE array_append(risk_flags, %(flag)s) END
WHERE id = %(conversation_id)s
"""


def add_risk_flag(conn: psycopg.Connection, conversation_id: str, flag: RiskFlag) -> None:
    """Record a flag once; the MCP server reads it before any money moves."""
    conn.execute(ADD_FLAG, {"flag": flag.value, "conversation_id": conversation_id})
