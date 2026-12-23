"""Conversation risk flags set by the input guard (#24).

Revision ID: 0006
Revises: 0005
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0006_risk_flags.sql")


def downgrade() -> None:
    raise NotImplementedError("restore from a backup; risk flags are part of the record")
