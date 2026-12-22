"""Run a migration's SQL file as one script on Alembic's connection."""

from pathlib import Path

from alembic import op

VERSIONS = Path(__file__).parent / "versions"


def run_sql_file(name: str) -> None:
    """Execute `versions/<name>` without bind-parameter parsing (multi-statement script)."""
    script = (VERSIONS / name).read_text(encoding="utf-8")
    driver = op.get_bind().connection.driver_connection
    if driver is None:
        raise RuntimeError("no driver connection")
    driver.execute(script.encode("utf-8"))
