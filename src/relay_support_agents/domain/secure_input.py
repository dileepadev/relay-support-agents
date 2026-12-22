"""One-time codes for address changes (R8), kept out of every model's context.

When `update_shipping_address` returns `NEEDS_SECURE_INPUT`, the API (#28) calls `create`,
sends the code to the customer (simulated in the demo) and shows a secure input field. The
customer types the code there; the API calls `verify`. The Actions agent then retries the tool
with the same idempotency key, and the MCP server calls `consume`, which succeeds only for a
verified, unexpired, unused check of that customer, order and draft.

The code itself is never stored, logged or returned by a tool: only its SHA-256 hash is kept,
and only `create`'s caller (the API) ever holds the code.

SECURITY-SENSITIVE: a change here needs a line-by-line human review.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

CODE_DIGITS = 6
CODE_LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class AddressCheck:
    """Which address change a code is for."""

    customer_id: str
    order_id: str
    address_draft_id: str


def hash_code(code: str) -> str:
    """SHA-256 of a code; the only form stored."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def new_code() -> str:
    """A random 6-digit code."""
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


CREATE = """
INSERT INTO secure_input_requests
  (id, customer_id, order_id, address_draft_id, code_hash, created_at, expires_at)
VALUES ('SI-' || nextval('secure_input_ids'), %(customer_id)s, %(order_id)s, %(draft_id)s,
        %(hash)s, %(now)s, %(expires)s)
RETURNING id
"""
PENDING = """
SELECT code_hash, attempts, expires_at FROM secure_input_requests
WHERE id = %s AND customer_id = %s AND status = 'pending'
FOR UPDATE
"""
COUNT_ATTEMPT = "UPDATE secure_input_requests SET attempts = attempts + 1 WHERE id = %s"
MARK_VERIFIED = (
    "UPDATE secure_input_requests SET status = 'verified', verified_at = %s WHERE id = %s"
)
CONSUME = """
UPDATE secure_input_requests SET status = 'used'
WHERE id = (
  SELECT id FROM secure_input_requests
  WHERE customer_id = %(customer_id)s AND order_id = %(order_id)s
    AND address_draft_id = %(draft_id)s AND status = 'verified' AND expires_at > %(now)s
  ORDER BY verified_at DESC LIMIT 1
  FOR UPDATE
)
RETURNING id
"""


def create(conn: psycopg.Connection, check: AddressCheck, now: datetime) -> tuple[str, str]:
    """A new pending check; returns its ID and the code (to send, never to log)."""
    code = new_code()
    params = {
        "customer_id": check.customer_id,
        "order_id": check.order_id,
        "draft_id": check.address_draft_id,
        "hash": hash_code(code),
        "now": now,
        "expires": now + CODE_LIFETIME,
    }
    row = conn.execute(CREATE, params).fetchone()
    if row is None:
        raise RuntimeError("the secure input insert returned no ID")
    return str(row[0]), code


def verify(
    conn: psycopg.Connection, request_id: str, customer_id: str, code: str, now: datetime
) -> bool:
    """True if `code` matches a pending, unexpired check of this customer with attempts left."""
    with conn.transaction():
        row = conn.execute(PENDING, (request_id, customer_id)).fetchone()
        if row is None:
            return False
        code_hash, attempts, expires_at = row
        if attempts >= MAX_ATTEMPTS or now >= expires_at:
            return False
        conn.execute(COUNT_ATTEMPT, (request_id,))
        if not hmac.compare_digest(str(code_hash), hash_code(code)):
            return False
        conn.execute(MARK_VERIFIED, (now, request_id))
        return True


def consume(conn: psycopg.Connection, check: AddressCheck, now: datetime) -> bool:
    """Use up a verified check for this exact change; True if there was one."""
    params = {
        "customer_id": check.customer_id,
        "order_id": check.order_id,
        "draft_id": check.address_draft_id,
        "now": now,
    }
    return conn.execute(CONSUME, params).fetchone() is not None
