"""ID sequences, approval token hashes, stored write results and one-time-code checks.

Revision ID: 0004
Revises: 0003
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0004_write_tools.sql")


def downgrade() -> None:
    raise NotImplementedError("restore from a backup; write results and approvals are records")
