"""The tamper-evident audit log (design §8.8): an append-only SHA-256 hash chain.

Each row stores `prev_hash` (the previous row's `row_hash`, or `GENESIS_HASH` for the first
row) and `row_hash = SHA-256(prev_hash || canonical_json(payload))`, where the payload is
every other column. Arguments are stored only as a hash. Appends take a transaction-scoped
advisory lock, so concurrent writers queue up instead of forking the chain. The app roles
can only INSERT and SELECT `audit_log` (migration 0002).

A chain alone proves that no row was changed, inserted or removed before its last row; it
can't show rows removed from the end. So a head (the newest row's ID and hash) is kept outside
the database: the daily retention job logs it (#154), and `verify_stored` with a recorded head
fails if that row is gone or its hash changed, unless retention pruned it.

Retention (#46): `prune_before` deletes rows older than a cutoff, as the owner role, and keeps
the last pruned row's hash in `audit_anchor`; verification then starts from that hash instead
of `GENESIS_HASH`. It never deletes the newest row, so `append` always has a row to chain to.

SECURITY-SENSITIVE (AGENTS.md, CODEOWNERS): a change here needs a line-by-line human review.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

import psycopg

GENESIS_HASH = "0" * 64
# Any fixed 64-bit key: every writer of the audit chain takes this lock before appending.
APPEND_LOCK_KEY = 0x5245_4C41_5941_5544  # "RELAYAUD"
HEAD_FORMAT = re.compile(r"(?P<row_id>[1-9][0-9]*):(?P<row_hash>[0-9a-f]{64})")


class ActorType(StrEnum):
    """Who acted (the `audit_log.actor_type` check constraint)."""

    AGENT = "agent"
    STAFF = "staff"
    SYSTEM = "system"


@dataclass(frozen=True)
class AuditEntry:
    """One event to record. `args_hash` comes from `hash_args`, never the raw arguments."""

    ts: datetime
    actor_type: ActorType
    actor_id: str
    action: str
    args_hash: str
    result_code: str
    conversation_id: str | None = None
    policy_version: str | None = None


@dataclass(frozen=True)
class AuditRow:
    """A stored row: the entry plus its position and hashes."""

    id: int
    entry: AuditEntry
    prev_hash: str
    row_hash: str


@dataclass(frozen=True)
class Head:
    """A position in the chain: a row's ID and hash, written `[row_id]:[row_hash]`."""

    row_id: int
    row_hash: str

    @classmethod
    def parse(cls, text: str) -> "Head":
        """A head as the retention job logs it (`audit_head`)."""
        match = HEAD_FORMAT.fullmatch(text.strip())
        if match is None:
            raise ValueError("a head is [row_id]:[row_hash], the hash as 64 lowercase hex digits")
        return cls(int(match["row_id"]), match["row_hash"])

    def __str__(self) -> str:
        return f"{self.row_id}:{self.row_hash}"


@dataclass(frozen=True)
class ChainCheck:
    """The result of verifying a chain. `first_broken_id` is None when the chain is intact."""

    rows_checked: int
    first_broken_id: int | None
    problem: str | None

    @property
    def ok(self) -> bool:
        """Whether every row checked out."""
        return self.first_broken_id is None


def canonical_json(value: Any) -> bytes:
    """Deterministic JSON: sorted keys, no spaces, UTF-8, decimals and times as strings."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_encode
    ).encode("utf-8")


def _encode(value: Any) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return _utc_iso(value)
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("audit times must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def hash_args(args: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a call's arguments; only this is stored."""
    return hashlib.sha256(canonical_json(dict(args))).hexdigest()


def entry_payload(entry: AuditEntry) -> dict[str, Any]:
    """Every column of the row except the hashes and the ID, as hashed."""
    return {
        "ts": _utc_iso(entry.ts),
        "actor_type": entry.actor_type.value,
        "actor_id": entry.actor_id,
        "conversation_id": entry.conversation_id,
        "action": entry.action,
        "args_hash": entry.args_hash,
        "result_code": entry.result_code,
        "policy_version": entry.policy_version,
    }


def compute_row_hash(prev_hash: str, entry: AuditEntry) -> str:
    """`SHA-256(prev_hash || canonical_json(payload))` as lowercase hex."""
    return hashlib.sha256(
        prev_hash.encode("ascii") + canonical_json(entry_payload(entry))
    ).hexdigest()


def verify_chain(rows: Iterable[AuditRow], start: str = GENESIS_HASH) -> ChainCheck:
    """Recompute the chain in ID order and report the first row that doesn't fit; `start` is
    the hash the first row must follow (`GENESIS_HASH`, or the anchor after pruning)."""
    expected_prev = start
    checked = 0
    for row in rows:
        checked += 1
        if row.prev_hash != expected_prev:
            return ChainCheck(checked, row.id, "prev_hash doesn't match the previous row")
        if row.row_hash != compute_row_hash(row.prev_hash, row.entry):
            return ChainCheck(checked, row.id, "row_hash doesn't match the row's contents")
        expected_prev = row.row_hash
    return ChainCheck(checked, None, None)


def check_head(rows: Sequence[AuditRow], anchor: Head | None, recorded: Head) -> str | None:
    """Why the chain no longer reaches a head recorded earlier, or None if it still does: the
    row must be stored with the same hash, unless retention pruned it (the anchor is at or past
    it). Removing rows from the end of the chain shows here and nowhere else. Retention deletes
    every row up to the anchor and never the newest one, so an anchor that isn't before a stored
    row was moved by hand, for example to pass a removed head off as pruned."""
    if anchor is not None and not rows:
        return f"no row is stored after the anchor, row {anchor.row_id}"
    if anchor is not None and rows[0].id <= anchor.row_id:
        return (
            f"the anchor, row {anchor.row_id}, isn't before row {rows[0].id}, the first one stored"
        )
    hashes = {row.id: row.row_hash for row in rows}
    if anchor is not None:
        hashes.setdefault(anchor.row_id, anchor.row_hash)  # the last pruned row keeps its hash
    if recorded.row_id in hashes:
        if hashes[recorded.row_id] != recorded.row_hash:
            return f"row {recorded.row_id}'s hash doesn't match the recorded head"
        return None
    if anchor is not None and recorded.row_id < anchor.row_id:
        return None  # retention pruned it
    return f"row {recorded.row_id}, the recorded head, is missing"


INSERT = (
    "INSERT INTO audit_log (ts, actor_type, actor_id, conversation_id, action, args_hash,"
    " result_code, policy_version, prev_hash, row_hash)"
    " VALUES (%(ts)s, %(actor_type)s, %(actor_id)s, %(conversation_id)s, %(action)s,"
    " %(args_hash)s, %(result_code)s, %(policy_version)s, %(prev_hash)s, %(row_hash)s)"
    " RETURNING id"
)
LAST_HASH = "SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1"
NEWEST = "SELECT id, row_hash FROM audit_log ORDER BY id DESC LIMIT 1"
SELECT_ALL = (
    "SELECT id, ts, actor_type, actor_id, conversation_id, action, args_hash, result_code,"
    " policy_version, prev_hash, row_hash FROM audit_log ORDER BY id"
)
ANCHOR = "SELECT row_id, row_hash FROM audit_anchor WHERE id = 1"
# The last row to prune: before the first row at or after the cutoff, and never the newest row.
LAST_PRUNED = (
    "SELECT id, row_hash FROM audit_log WHERE id < LEAST("
    " (SELECT min(id) FROM audit_log WHERE ts >= %s), (SELECT max(id) FROM audit_log))"
    " ORDER BY id DESC LIMIT 1"
)
SET_ANCHOR = (
    "INSERT INTO audit_anchor (id, row_id, row_hash, pruned_at) VALUES (1, %s, %s, %s)"
    " ON CONFLICT (id) DO UPDATE SET row_id = EXCLUDED.row_id, row_hash = EXCLUDED.row_hash,"
    " pruned_at = EXCLUDED.pruned_at"
)


def append(conn: psycopg.Connection, entry: AuditEntry) -> AuditRow:
    """Append one entry to the chain, serialized with every other writer."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (APPEND_LOCK_KEY,))
        last = conn.execute(LAST_HASH).fetchone()
        prev_hash = str(last[0]) if last else GENESIS_HASH
        row_hash = compute_row_hash(prev_hash, entry)
        params = {**entry_payload(entry), "ts": entry.ts}
        inserted = conn.execute(
            INSERT, {**params, "prev_hash": prev_hash, "row_hash": row_hash}
        ).fetchone()
    if inserted is None:
        raise RuntimeError("the audit insert returned no ID")
    return AuditRow(id=int(inserted[0]), entry=entry, prev_hash=prev_hash, row_hash=row_hash)


def read_chain(conn: psycopg.Connection) -> list[AuditRow]:
    """Every row, in ID order."""
    return [_row(values) for values in conn.execute(SELECT_ALL)]


def head(conn: psycopg.Connection) -> Head | None:
    """The newest row's position, None for an empty chain."""
    return _head(conn.execute(NEWEST).fetchone())


def anchor(conn: psycopg.Connection) -> Head | None:
    """The last pruned row's position, None if retention never pruned."""
    return _head(conn.execute(ANCHOR).fetchone())


def verify_stored(conn: psycopg.Connection, recorded: Head | None = None) -> ChainCheck:
    """Verify the chain as stored, from its anchor (`make verify-audit`, the ops console), and
    that it still reaches `recorded`, a head kept outside the database, when one is given."""
    rows, start = read_chain(conn), anchor(conn)
    check = verify_chain(rows, start.row_hash if start else GENESIS_HASH)
    if not check.ok or recorded is None:
        return check
    problem = check_head(rows, start, recorded)
    return check if problem is None else ChainCheck(check.rows_checked, recorded.row_id, problem)


def prune_before(conn: psycopg.Connection, cutoff: datetime, now: datetime) -> int:
    """Delete the rows older than `cutoff` (retention, as the owner role) and anchor the chain
    at the last one deleted; returns how many went. Serialized with `append`."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (APPEND_LOCK_KEY,))
        last = conn.execute(LAST_PRUNED, (cutoff,)).fetchone()
        if last is None:
            return 0
        conn.execute(SET_ANCHOR, (last[0], last[1], now))
        deleted = conn.execute("DELETE FROM audit_log WHERE id <= %s", (last[0],))
        return deleted.rowcount


def _head(values: tuple[Any, ...] | None) -> Head | None:
    return Head(int(values[0]), str(values[1])) if values else None


def _row(values: tuple[Any, ...]) -> AuditRow:
    (row_id, ts, actor_type, actor_id, conversation_id, action, args_hash, result_code,
     policy_version, prev_hash, row_hash) = values  # fmt: skip
    entry = AuditEntry(
        ts=ts,
        actor_type=ActorType(actor_type),
        actor_id=actor_id,
        action=action,
        args_hash=str(args_hash),
        result_code=result_code,
        conversation_id=conversation_id,
        policy_version=policy_version,
    )
    return AuditRow(id=int(row_id), entry=entry, prev_hash=str(prev_hash), row_hash=str(row_hash))
