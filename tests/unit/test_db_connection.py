"""The owner URL gets the psycopg driver name that SQLAlchemy needs."""

import pytest

from relay_support_agents.db.connection import owner_database_url, sqlalchemy_url


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg"])
def test_postgres_urls_name_the_psycopg_driver(scheme: str) -> None:
    assert sqlalchemy_url(f"{scheme}://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"


@pytest.mark.parametrize("url", ["mysql://u@h/db", "not a url"])
def test_other_urls_are_refused(url: str) -> None:
    with pytest.raises(ValueError, match=r"postgresql://"):
        sqlalchemy_url(url)


def test_the_owner_url_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://owner:pw@h/db")

    assert owner_database_url() == "postgresql://owner:pw@h/db"
