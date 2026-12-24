"""Approval results to an open chat stream on any API instance (Postgres LISTEN/NOTIFY).

The instance that handles the specialist's decision resumes the conversation and publishes
the outcome; every instance with that conversation's stream open is listening. The payload
holds IDs, the decision and the templated reply: no token, no code, no customer data beyond
the reply the customer sees anyway.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from typing import Any

import psycopg

CHANNEL = "relay_conversation_events"


@dataclass(frozen=True)
class Resolved:
    conversation_id: str
    approval_id: str
    approved: bool
    reply: str
    reference: str | None


def publish(conn: psycopg.Connection, resolved: Resolved) -> None:
    conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL, json.dumps(asdict(resolved))))


def parse(payload: str) -> Resolved | None:
    try:
        data: dict[str, Any] = json.loads(payload)
        return Resolved(**data)
    except (ValueError, TypeError):
        return None


async def listen(url: str, conversation_id: str, options: str = "") -> AsyncIterator[Resolved]:
    """Outcomes for one conversation, as they are published; runs until cancelled."""
    conn = await psycopg.AsyncConnection.connect(url, autocommit=True, options=options or None)
    async with conn:
        await conn.execute(f"LISTEN {CHANNEL}")
        async for note in conn.notifies():
            resolved = parse(note.payload)
            if resolved is not None and resolved.conversation_id == conversation_id:
                yield resolved
