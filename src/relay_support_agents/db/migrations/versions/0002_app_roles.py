"""The app roles and their grants; INSERT and SELECT only on audit_log.

Revision ID: 0002
Revises: 0001
"""

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0002_app_roles.sql")


def downgrade() -> None:
    raise NotImplementedError("roles are shared across schemas; revoke grants by hand")
