"""Approval results to an open chat stream on any API instance (Postgres LISTEN/NOTIFY).

The instance that handles the specialist's decision resumes the conversation and publishes
the outcome; every instance with that conversation's stream open is listening. The payload
holds IDs, the decision and the templated reply: no token, no code, no customer data beyond
the reply the customer sees anyway.

A notice reaches only the connections already listening, so a stream that opens after the
decision replays it from the approval row and the saved conversation (`already_resolved`).
"""

import json
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from contextlib import aclosing, asynccontextmanager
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


@asynccontextmanager
async def subscribe(
    url: str, conversation_id: str, options: str = ""
) -> AsyncIterator[AsyncIterator[Resolved]]:
    """Listen first, then hand back the conversation's outcomes as they are published.

    `LISTEN` has run when this returns, so a check made inside it can't miss an outcome:
    whatever is published after the check arrives through the iterator (psycopg keeps
    notices that come in before the iterator starts).
    """
    conn = await psycopg.AsyncConnection.connect(url, autocommit=True, options=options or None)
    async with conn:
        await conn.execute(f"LISTEN {CHANNEL}")
        # Close the iterator before the connection: `notifies()` holds the connection's lock.
        async with aclosing(outcomes(conn, conversation_id)) as stream:
            yield stream


async def outcomes(conn: psycopg.AsyncConnection, conversation_id: str) -> AsyncGenerator[Resolved]:
    async for note in conn.notifies():
        resolved = parse(note.payload)
        if resolved is not None and resolved.conversation_id == conversation_id:
            yield resolved


# An approval's status once a specialist decided it: `used` is an approval whose action ran.
DECIDED = {"approved": True, "used": True, "rejected": False}


@dataclass(frozen=True)
class LastTurn:
    """The conversation's last saved turn: the approval that woke it, its reply and receipt."""

    approval_id: str | None
    reply: str
    reference: str | None


def already_resolved(
    conversation_id: str,
    approval_id: str,
    approval: Mapping[str, Any] | None,
    status: str | None,
    last: LastTurn | None,
) -> Resolved | None:
    """The outcome a stream missed because it was published before the stream listened.

    None while the outcome can still arrive: the approval is undecided, or the decision's
    turn may still be running. `decide` marks the conversation active after that turn is
    saved and before it publishes, so a stream that still sees it waiting gets the notice.
    """
    if approval is None or approval["conversation_id"] != conversation_id:
        return None
    approved = DECIDED.get(approval["status"])
    if approved is None or status in (None, "waiting_approval"):
        return None
    if last is None or last.approval_id != approval_id:
        # A later turn already ran; the decision's reply is in the transcript.
        return Resolved(conversation_id, approval_id, approved, "", None)
    return Resolved(conversation_id, approval_id, approved, last.reply, last.reference)
