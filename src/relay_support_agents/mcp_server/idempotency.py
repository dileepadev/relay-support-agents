"""Stored results: a retry with the same idempotency key gets the original result back.

Each write call runs in one transaction, holding an advisory lock on its key, so two
concurrent calls with the same key run one after the other. A final result is stored with
the customer, the tool and the hash of the other arguments; a later call with the same key
gets it back only if all three match, and `INVALID_ARGUMENT` otherwise.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from relay_support_agents.mcp_server.tool_audit import ToolOutcome

FETCH = """
SELECT customer_id, tool, args_hash, code, result FROM tool_results WHERE idempotency_key = %s
"""
SAVE = """
INSERT INTO tool_results (idempotency_key, customer_id, tool, args_hash, code, result)
VALUES (%s, %s, %s, %s, %s, %s)
"""


@dataclass(frozen=True)
class CallKey:
    """What a stored result is for."""

    idempotency_key: str
    customer_id: str
    tool: str
    args_hash: str


def stored(conn: psycopg.Connection, key: CallKey) -> ToolOutcome | None:
    """The stored result for this key; `INVALID_ARGUMENT` if it was for a different call."""
    row = conn.execute(FETCH, (key.idempotency_key,)).fetchone()
    if row is None:
        return None
    customer_id, tool, args_hash, code, result = row
    if (customer_id, tool, args_hash) != (key.customer_id, key.tool, key.args_hash):
        return ToolOutcome(
            code="INVALID_ARGUMENT",
            data={"fields": ["idempotency_key"]},
            summary="Invalid argument: idempotency_key was used for a different request.",
        )
    return ToolOutcome(
        code=code,
        data=result["data"],
        policy_version=result["policy_version"],
        summary=result["summary"],
    )


def save(conn: psycopg.Connection, key: CallKey, outcome: ToolOutcome) -> None:
    """Store a final result under its key."""
    result: Mapping[str, Any] = {
        "data": dict(outcome.data),
        "policy_version": outcome.policy_version,
        "summary": outcome.summary,
    }
    params = (key.idempotency_key, key.customer_id, key.tool, key.args_hash, outcome.code)
    conn.execute(SAVE, (*params, Jsonb(result)))
