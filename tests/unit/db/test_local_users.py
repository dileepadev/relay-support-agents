import pytest

from relay_support_agents.db.local_users import NotLocalError, require_local


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://o:p@localhost:5432/db",
        "postgresql://o:p@127.0.0.1/db",
        "postgresql://o:p@postgres/db",
    ],
)
def test_local_databases_are_allowed(url: str) -> None:
    require_local(url)


def test_a_remote_database_is_refused() -> None:
    with pytest.raises(NotLocalError, match="local databases only"):
        require_local("postgresql://o:p@db.example.com:5432/relay")
