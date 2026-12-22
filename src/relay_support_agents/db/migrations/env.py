"""Alembic environment: plain SQL migrations, run online as the owner role."""

from alembic import context
from sqlalchemy import create_engine, pool

from relay_support_agents.db.connection import owner_database_url, sqlalchemy_url


def run_migrations() -> None:
    """Apply migrations over one connection (a caller may pass its own in `attributes`)."""
    connection = context.config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    url = sqlalchemy_url(owner_database_url())
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
