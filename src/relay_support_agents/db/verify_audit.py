"""`make verify-audit`: recompute the audit hash chain and report the first broken link.

Exits 0 when the chain is intact and 1 at the first row that doesn't fit.
"""

import sys

import psycopg

from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.audit import read_chain, verify_chain
from relay_support_agents.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


def main() -> int:
    """Verify the chain in the database at `MIGRATION_DATABASE_URL`."""
    configure_logging()
    with psycopg.connect(owner_database_url()) as conn:
        check = verify_chain(read_chain(conn))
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
    sys.exit(main())
