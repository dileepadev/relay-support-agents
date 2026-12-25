"""The deploy job's database step (#48): migrate, then create the app's login users.

The deploy workflow runs `python -m relay_support_agents.db.deploy` once per deploy, as a
one-off task on the job task definition, before the services move to the new image. It
connects as the owner role (`MIGRATION_DATABASE_URL`) and gives `relay_api` and `relay_mcp`
the passwords Terraform keeps in Secrets Manager (`RELAY_API_DB_PASSWORD`,
`RELAY_MCP_DB_PASSWORD`). Unlike `make local-users` it accepts a database on another machine:
that is what it is for. It reads the environment only, never `.env`.
"""

import psycopg
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, pool

from relay_support_agents.db.connection import owner_database_url, sqlalchemy_url
from relay_support_agents.db.local_users import app_users, ensure_user
from relay_support_agents.db.migrate import upgrade_to_head
from relay_support_agents.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


class DeployUserSettings(BaseSettings):
    """`RELAY_API_DB_PASSWORD` and `RELAY_MCP_DB_PASSWORD`, from the task's secrets."""

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    relay_api_db_password: SecretStr
    relay_mcp_db_password: SecretStr


def migrate(url: str) -> None:
    """Apply every migration as the owner role; a database already at head is unchanged."""
    engine = create_engine(sqlalchemy_url(url), poolclass=pool.NullPool)
    with engine.begin() as connection:
        upgrade_to_head(connection)


def create_login_users(url: str, settings: DeployUserSettings) -> None:
    """Create `relay_api` and `relay_mcp`, or reset their passwords to the current secrets."""
    users = app_users(settings.relay_api_db_password, settings.relay_mcp_db_password)
    with psycopg.connect(url, autocommit=True) as conn:
        for user in users:
            ensure_user(conn, user)
            logger.info("login user is ready", extra={"user": user.name, "group": user.group})


def main() -> None:
    configure_logging()
    url = owner_database_url()
    migrate(url)
    logger.info("migrations applied")
    create_login_users(url, DeployUserSettings())  # type: ignore[call-arg]  # from the environment


if __name__ == "__main__":
    main()
