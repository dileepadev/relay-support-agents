"""`make seed`: migrate, then rebuild the synthetic store as the owner role."""

from datetime import UTC, datetime

from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.db.seed.reseed import reseed
from relay_support_agents.observability.logging import configure_logging


def main() -> None:
    """Apply migrations, then replace the database contents with the seed."""
    configure_logging()
    reseed(owner_database_url(), datetime.now(UTC))


if __name__ == "__main__":
    main()
