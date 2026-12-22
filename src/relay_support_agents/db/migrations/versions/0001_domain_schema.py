"""The domain schema (design §9), from the Phase 0 draft.

Revision ID: 0001
Revises:
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0001_domain_schema.sql")


def downgrade() -> None:
    raise NotImplementedError("the first migration has no downgrade; drop the database instead")
