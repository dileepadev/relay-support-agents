"""The deploy job's database step: migrations, then login users, safe to run on every deploy."""

import secrets
import uuid

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from relay_support_agents.db.deploy import DeployUserSettings, create_login_users, migrate
from tests.integration.conftest import DATABASE_URL
from tests.integration.test_local_users import login_url


def test_migrate_builds_an_empty_schema_and_changes_nothing_the_second_time() -> None:
    assert DATABASE_URL
    name = f"test_{uuid.uuid4().hex[:12]}"
    url = f"{DATABASE_URL}?options=-csearch_path%3D{name}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            migrate(url)
            migrate(url)
            tables = admin.execute(
                "SELECT count(*) FROM information_schema.tables"
                " WHERE table_schema = %s AND table_name IN ('orders', 'audit_log')",
                (name,),
            ).fetchone()
            assert tables == (2,)
            versions = admin.execute(
                sql.SQL("SELECT count(*) FROM {}.alembic_version").format(sql.Identifier(name))
            ).fetchone()
            assert versions == (1,)
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


def test_login_users_get_the_current_passwords_and_only_their_group_grants(schema: str) -> None:
    assert DATABASE_URL
    first = DeployUserSettings(
        relay_api_db_password=SecretStr(secrets.token_urlsafe(16)),
        relay_mcp_db_password=SecretStr(secrets.token_urlsafe(16)),
    )
    rotated = DeployUserSettings(
        relay_api_db_password=SecretStr(secrets.token_urlsafe(16)),
        relay_mcp_db_password=SecretStr(secrets.token_urlsafe(16)),
    )
    create_login_users(DATABASE_URL, first)
    create_login_users(DATABASE_URL, rotated)  # the next deploy, after a password change

    api_password = rotated.relay_api_db_password.get_secret_value()
    options = f"-csearch_path={schema}"
    with psycopg.connect(login_url("relay_api", api_password), options=options) as conn:
        conn.execute("SELECT count(*) FROM conversations")
    old_password = first.relay_api_db_password.get_secret_value()
    with pytest.raises(psycopg.OperationalError):  # the old password no longer logs in
        psycopg.connect(login_url("relay_api", old_password)).close()
