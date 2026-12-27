"""`make verify-audit`: recompute the audit hash chain and report the first broken link.

Exits 0 when the chain is intact and 1 at the first row that doesn't fit. With
`HEAD=[row_id]:[row_hash]` (`--head`), a head the retention job logged earlier (`audit_head`),
it also fails if rows were removed from the end of the chain since (#154).
"""

import argparse
import sys
from collections.abc import Sequence

import psycopg

from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.audit import Head, verify_stored
from relay_support_agents.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="make verify-audit")
    parser.add_argument(
        "--head", type=Head.parse, help="a recorded head, [row_id]:[row_hash], to check against"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] = ()) -> int:
    """Verify the chain in the database at `MIGRATION_DATABASE_URL`."""
    args = parse_args(argv)
    configure_logging()
    with psycopg.connect(owner_database_url()) as conn:
        check = verify_stored(conn, args.head)
    if check.ok:
        logger.info("audit chain intact", extra={"rows_checked": check.rows_checked})
        return 0
    logger.error(
        "audit chain broken",
        extra={
            "rows_checked": check.rows_checked,
            "first_broken_id": check.first_broken_id,
            "problem": check.problem,
        },
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
