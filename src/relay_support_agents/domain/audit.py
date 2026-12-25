"""The tamper-evident audit log (design §8.8): an append-only SHA-256 hash chain.

Each row stores `prev_hash` (the previous row's `row_hash`, or `GENESIS_HASH` for the first
row) and `row_hash = SHA-256(prev_hash || canonical_json(payload))`, where the payload is
every other column. Arguments are stored only as a hash. Appends take a transaction-scoped
advisory lock, so concurrent writers queue up instead of forking the chain. The app roles
can only INSERT and SELECT `audit_log` (migration 0002).

Limitation: a chain proves that no row was changed, inserted or removed before the last
row. Removing rows from the end is detectable only against a copy of the last hash kept
elsewhere (for example in the logs that `append` writes).

Retention (#46): `prune_before` deletes rows older than a cutoff, as the owner role, and keeps
the last pruned row's hash in `audit_anchor`; verification then starts from that hash instead
of `GENESIS_HASH`. It never deletes the newest row, so `append` always has a row to chain to.

SECURITY-SENSITIVE (AGENTS.md, CODEOWNERS): a change here needs a line-by-line human review.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

import psycopg

GENESIS_HASH = "0" * 64
# Any fixed 64-bit key: every writer of the audit chain takes this lock before appending.
APPEND_LOCK_KEY = 0x5245_4C41_5941_5544  # "RELAYAUD"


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


INSERT = (
    "INSERT INTO audit_log (ts, actor_type, actor_id, conversation_id, action, args_hash,"
    " result_code, policy_version, prev_hash, row_hash)"
    " VALUES (%(ts)s, %(actor_type)s, %(actor_id)s, %(conversation_id)s, %(action)s,"
    " %(args_hash)s, %(result_code)s, %(policy_version)s, %(prev_hash)s, %(row_hash)s)"
    " RETURNING id"
)
LAST_HASH = "SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1"
SELECT_ALL = (
    "SELECT id, ts, actor_type, actor_id, conversation_id, action, args_hash, result_code,"
    " policy_version, prev_hash, row_hash FROM audit_log ORDER BY id"
)
ANCHOR = "SELECT row_hash FROM audit_anchor WHERE id = 1"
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


def chain_start(conn: psycopg.Connection) -> str:
    """The hash the first stored row follows: the anchor after pruning, else `GENESIS_HASH`."""
    anchor = conn.execute(ANCHOR).fetchone()
    return str(anchor[0]) if anchor else GENESIS_HASH


def verify_stored(conn: psycopg.Connection) -> ChainCheck:
    """Verify the chain as stored, from its anchor (`make verify-audit`, the ops console)."""
    return verify_chain(read_chain(conn), chain_start(conn))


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
