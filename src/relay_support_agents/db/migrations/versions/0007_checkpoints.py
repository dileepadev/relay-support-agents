"""LangGraph checkpoint tables for the orchestrator (#21).

Revision ID: 0007
Revises: 0006

The saver's own migrations, applied here as the owner so the API's role needs no CREATE
privilege. Indexes are built without CONCURRENTLY because this runs in a transaction on
empty tables. Each version is recorded, so the saver's `setup()` would find nothing to do.
The grants are in 0007_checkpoints.sql.
"""

from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    driver = op.get_bind().connection.driver_connection
    if driver is None:
        raise RuntimeError("no driver connection")
    for version, statement in enumerate(PostgresSaver.MIGRATIONS):
        driver.execute(statement.replace(" CONCURRENTLY", "").encode("utf-8"))
        driver.execute("INSERT INTO checkpoint_migrations (v) VALUES (%s)", (version,))
    run_sql_file("0007_checkpoints.sql")


def downgrade() -> None:
    raise NotImplementedError("restore from a backup; checkpoints are conversation state")
