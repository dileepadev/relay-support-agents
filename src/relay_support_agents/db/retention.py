"""`make retention`: delete transcripts after 30 days and audit rows after a year (#46).

Design §15: conversation transcripts are personal data, kept 30 days; the audit log is a
business record, kept a year. Transcripts live in the LangGraph checkpoints, so a conversation
older than 30 days loses its checkpoints and records when (`transcript_deleted_at`); its row,
tickets and handoffs stay, and hold no message text. Audit rows go through
`domain.audit.prune_before`, which keeps the chain verifiable.

Runs as the owner role (`MIGRATION_DATABASE_URL`), because the app roles can't delete audit
rows. Run it once a day; in AWS a schedule does (#47). Safe to run again at any time.

Each run also logs the audit chain's head and anchor (`[row_id]:[row_hash]`). The logs are
kept outside the database, so a head logged earlier lets `make verify-audit HEAD=...` show
rows removed from the end of the chain (#154).
"""

import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg import sql

from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.audit import Head, anchor, head, prune_before
from relay_support_agents.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)

TRANSCRIPT_DAYS = 30
AUDIT_DAYS = 365
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
OLD_CONVERSATIONS = (
    "SELECT id FROM conversations WHERE started_at < %s AND transcript_deleted_at IS NULL"
)
CLOSE = (
    "UPDATE conversations SET transcript_deleted_at = %s, status = 'closed',"
    " ended_at = coalesce(ended_at, %s) WHERE id = ANY(%s)"
)


@dataclass(frozen=True)
class Retention:
    """What one run removed."""

    transcripts: int
    audit_rows: int


def purge_transcripts(conn: psycopg.Connection, cutoff: datetime, now: datetime) -> int:
    """Delete the checkpoints of conversations started before `cutoff`; returns how many."""
    with conn.transaction():
        ids = [str(row[0]) for row in conn.execute(OLD_CONVERSATIONS, (cutoff,))]
        for table in CHECKPOINT_TABLES:
            delete = sql.SQL("DELETE FROM {} WHERE thread_id = ANY(%s)")
            conn.execute(delete.format(sql.Identifier(table)), (ids,))
        conn.execute(CLOSE, (now, now, ids))
    return len(ids)


def apply_retention(conn: psycopg.Connection, now: datetime) -> Retention:
    transcripts = purge_transcripts(conn, now - timedelta(days=TRANSCRIPT_DAYS), now)
    audit_rows = prune_before(conn, now - timedelta(days=AUDIT_DAYS), now)
    return Retention(transcripts, audit_rows)


def main() -> int:
    configure_logging()
    with psycopg.connect(owner_database_url()) as conn:
        done = apply_retention(conn, datetime.now(UTC))
        newest, start = head(conn), anchor(conn)
    logger.info(
        "retention applied",
        extra={"transcripts_deleted": done.transcripts, "audit_rows_pruned": done.audit_rows},
    )
    logger.info("audit head", extra={"audit_head": _text(newest), "audit_anchor": _text(start)})
    return 0


def _text(position: Head | None) -> str | None:
    return str(position) if position else None


if __name__ == "__main__":
    sys.exit(main())
