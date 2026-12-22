"""Address drafts created by the API (#26).

Revision ID: 0005
Revises: 0004
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0005_address_drafts.sql")


def downgrade() -> None:
    raise NotImplementedError(
        "restore from a backup; drafts are referenced by one-time-code checks"
    )
