"""Cost per conversation and per day, for the ops view and the daily budget cap (#45).

Revision ID: 0008
Revises: 0007
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0008_spend.sql")


def downgrade() -> None:
    raise NotImplementedError("restore from a backup; spend is part of the record")
