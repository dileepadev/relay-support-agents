"""`make seed`: migrate, then rebuild the synthetic store as the owner role."""

from datetime import UTC, datetime

import psycopg
from sqlalchemy import create_engine, pool

from relay_support_agents.db.connection import owner_database_url, sqlalchemy_url
from relay_support_agents.db.migrate import upgrade_to_head
from relay_support_agents.db.seed.fixtures import load_fixture_set, resolve_tables
from relay_support_agents.db.seed.generate import SEED, combine, dataset_hash, generate
from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.db.seed.load import seed_database
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


def main() -> None:
    """Apply migrations, then replace the database contents with the seed."""
    configure_logging()
    url = owner_database_url()
    engine = create_engine(sqlalchemy_url(url), poolclass=pool.NullPool)
    with engine.begin() as connection:
        upgrade_to_head(connection)
    tables = combine(load_fixture_set(), generate(SEED))
    now = datetime.now(UTC)
    with psycopg.connect(url) as conn:
        articles = help_article_rows(load_policy(), now)
        seed_database(conn, resolve_tables(tables, now), now, articles)
    counts = {table: len(rows) for table, rows in tables.items()}
    logger.info("seeded", extra={"dataset_hash": dataset_hash(tables), "rows": counts})


if __name__ == "__main__":
    main()
