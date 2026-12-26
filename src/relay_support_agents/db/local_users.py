"""Local login users for the two app roles: the local demo and the end-to-end test.

The migrations create only NOLOGIN group roles; a deployed stack gets its login users from the
platform. This creates `relay_api` (in `relay_support_agents_api`) and `relay_mcp` (in
`relay_support_agents_mcp`) with passwords from the environment, and refuses any database that
isn't on this machine.
"""

import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from relay_support_agents.db.connection import owner_database_url

log = logging.getLogger(__name__)

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})


class LocalUserSettings(BaseSettings):
    """`LOCAL_API_DB_PASSWORD` and `LOCAL_MCP_DB_PASSWORD`; no defaults."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    local_api_db_password: SecretStr
    local_mcp_db_password: SecretStr


@dataclass(frozen=True)
class LoginUser:
    name: str
    group: str
    password: SecretStr


class NotLocalError(RuntimeError):
    """The owner URL points at a database on another machine."""


def require_local(url: str) -> None:
    host = urlsplit(url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise NotLocalError(f"refusing to create login users on {host!r}: local databases only")


def ensure_user(conn: psycopg.Connection, user: LoginUser) -> None:
    """Create the login user, or reset its password; it inherits only its group's grants."""
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user.name,)).fetchone()
    password = sql.Literal(user.password.get_secret_value())
    name = sql.Identifier(user.name)
    if exists:
        conn.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(name, password))
    else:
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(
                name, password, sql.Identifier(user.group)
            )
        )


def app_users(api_password: SecretStr, mcp_password: SecretStr) -> tuple[LoginUser, LoginUser]:
    """The API's and the MCP server's login users, each in its group role."""
    return (
        LoginUser("relay_api", "relay_support_agents_api", api_password),
        LoginUser("relay_mcp", "relay_support_agents_mcp", mcp_password),
    )


def users(settings: LocalUserSettings) -> tuple[LoginUser, LoginUser]:
    return app_users(settings.local_api_db_password, settings.local_mcp_db_password)


def create_local_users(url: str, settings: LocalUserSettings) -> None:
    require_local(url)
    with psycopg.connect(url, autocommit=True) as conn:
        for user in users(settings):
            ensure_user(conn, user)
            log.info("login user %s is ready (member of %s)", user.name, user.group)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = LocalUserSettings()  # type: ignore[call-arg]  # filled from the environment
    create_local_users(owner_database_url(), settings)


if __name__ == "__main__":
    main()
