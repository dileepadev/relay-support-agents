"""Database connection settings for the owner role, used by migrations and the seed.

The app's own processes connect as `relay_support_agents_api` or `relay_support_agents_mcp`
through `Settings.database_url`; only migrations and the seed use the owner role.
"""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class MigrationSettings(BaseSettings):
    """The owner role's database URL (`MIGRATION_DATABASE_URL`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    migration_database_url: SecretStr


def sqlalchemy_url(url: str) -> str:
    """A `postgresql://` URL with the psycopg 3 driver named, as SQLAlchemy needs it."""
    scheme, sep, rest = url.partition("://")
    if not sep or scheme not in {"postgresql", "postgres", "postgresql+psycopg"}:
        raise ValueError("expected a postgresql:// URL")
    return f"postgresql+psycopg://{rest}"


def owner_database_url() -> str:
    """The owner role's URL, read from the environment or `.env`."""
    settings = MigrationSettings()  # type: ignore[call-arg]  # filled from the environment
    return settings.migration_database_url.get_secret_value()
