"""Full-text search over the help center: a stored tsvector and a GIN index.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

from relay_support_agents.db.migrations.sql import run_sql_file

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0003_help_search.sql")


def downgrade() -> None:
    op.execute("DROP INDEX help_articles_search_idx")
    op.execute("ALTER TABLE help_articles DROP COLUMN search")
