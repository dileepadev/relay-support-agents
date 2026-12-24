"""`make local-users`: login users that get only their group role's grants."""

import secrets
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from pydantic import SecretStr

from relay_support_agents.db.local_users import LocalUserSettings, create_local_users
from tests.integration.conftest import DATABASE_URL


def login_url(user: str, password: str) -> str:
    assert DATABASE_URL
    parts = urlsplit(DATABASE_URL)
    netloc = f"{user}:{password}@{parts.hostname}:{parts.port or 5432}"
    return urlunsplit(parts._replace(netloc=netloc))


def test_local_users_log_in_with_only_their_group_grants(schema: str) -> None:
    assert DATABASE_URL
    api_password, mcp_password = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    settings = LocalUserSettings(
        local_api_db_password=SecretStr(api_password),
        local_mcp_db_password=SecretStr(mcp_password),
    )
    create_local_users(DATABASE_URL, settings)
    create_local_users(DATABASE_URL, settings)  # running it again only resets the passwords

    options = f"-csearch_path={schema}"
    with psycopg.connect(login_url("relay_api", api_password), options=options) as conn:
        assert conn.execute("SELECT current_user").fetchone() == ("relay_api",)
        conn.execute("SELECT count(*) FROM conversations")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE orders SET status = status")
    with psycopg.connect(login_url("relay_mcp", mcp_password), options=options) as conn:
        conn.execute("UPDATE orders SET status = status")
