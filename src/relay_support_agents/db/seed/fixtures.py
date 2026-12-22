"""Load the hand-made edge-case fixtures and resolve their relative times.

The fixture files describe rows table by table, with times written relative to the moment
the seed runs (for example `delivered_days_ago: 29`). `resolve_rows` turns them into column
values for a given `now`, so the same file gives the same boundaries on every run.
`make seed` writes them to Postgres with the generated rows (`generate.py`, `load.py`).
"""

import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

FIXTURES_DIR = Path(__file__).parent / "fixtures"
V0_FIXTURES = FIXTURES_DIR / "customers_v0.yaml"

# Insert order that satisfies the foreign keys in the domain schema (migration 0001).
TABLE_ORDER = (
    "customers",
    "addresses",
    "products",
    "orders",
    "order_items",
    "payments",
    "shipments",
    "refunds",
    "store_credits",
    "reviews",
)

_RELATIVE_KEY = re.compile(r"^(?P<column>[a-z_]+)_(?P<unit>days_ago|hours_ago|days_from_now)$")

Scalar = str | int | bool | None
Row = dict[str, Scalar]


class FixtureInfo(BaseModel):
    """A named starting state that scenarios refer to with `seed_fixture`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customer_id: str = Field(pattern=r"^C-\d{3,}$")
    covers: tuple[str, ...] = Field(min_length=1)
    description: str


class FixtureSet(BaseModel):
    """Named fixtures plus the rows they need, keyed by table."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fixtures: dict[str, FixtureInfo]
    customers: list[Row]
    addresses: list[Row]
    products: list[Row]
    orders: list[Row]
    order_items: list[Row]
    payments: list[Row]
    shipments: list[Row]
    refunds: list[Row]
    store_credits: list[Row]
    reviews: list[Row]

    def table(self, name: str) -> list[Row]:
        """Return the raw rows of one table, before relative times are resolved."""
        if name not in TABLE_ORDER:
            raise KeyError(name)
        rows: list[Row] = getattr(self, name)
        return rows


def load_fixture_set(path: Path = V0_FIXTURES) -> FixtureSet:
    """Parse and validate a fixture file."""
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return FixtureSet.model_validate(data)


def resolve_value(key: str, value: Scalar, now: datetime) -> tuple[str, Scalar | datetime]:
    """Map one fixture key to a column name and value, resolving relative times."""
    match = _RELATIVE_KEY.match(key)
    if match is None:
        return key, value
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} must be an integer, got {value!r}")
    unit = match["unit"]
    delta = timedelta(hours=value) if unit == "hours_ago" else timedelta(days=value)
    when = now + delta if unit == "days_from_now" else now - delta
    return f"{match['column']}_at", when


def resolve_rows(fixture_set: FixtureSet, now: datetime) -> dict[str, list[dict[str, Any]]]:
    """Return every table's rows as column values for the given `now`, in insert order."""
    return resolve_tables({table: fixture_set.table(table) for table in TABLE_ORDER}, now)


def resolve_tables(
    tables: Mapping[str, list[Row]], now: datetime
) -> dict[str, list[dict[str, Any]]]:
    """Resolve the relative times of rows keyed by table, in insert order."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return {
        table: [dict(resolve_value(k, v, now) for k, v in row.items()) for row in tables[table]]
        for table in TABLE_ORDER
    }
