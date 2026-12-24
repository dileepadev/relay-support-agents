"""The Postgres checkpointer, so a conversation resumes after an API restart (§8.4).

Its tables come from migration 0007, not from the saver's own `setup()`: the API's role
can't create tables. The connection settings are the ones the saver requires.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row


@asynccontextmanager
async def open_checkpointer(url: str, *, options: str = "") -> AsyncIterator[AsyncPostgresSaver]:
    """A saver on its own connection; `options` sets the search path or role in tests."""
    conn: AsyncConnection[DictRow] = await AsyncConnection.connect(
        url, autocommit=True, prepare_threshold=0, row_factory=dict_row, options=options or None
    )
    async with conn:
        yield AsyncPostgresSaver(conn)
