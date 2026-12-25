"""Privacy: anonymize a customer, transcript retention and audit-log pruning (#46).

Revision ID: 0009
Revises: 0008
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0009_privacy.sql")


def downgrade() -> None:
    raise NotImplementedError("restore from a backup; anonymized data can't come back")
