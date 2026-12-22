"""Customer-typed addresses, validated in code and stored as drafts (design §8.3, R8).

Only the draft's ID crosses a handoff; the Actions agent never sees address text. The API
creates drafts; the MCP server applies one after the one-time code is verified.
"""

from typing import Annotated, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

LINE_CHARS = r"^[A-Za-z0-9 .,'#/\-]+$"
Line = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=LINE_CHARS)
]
City = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=LINE_CHARS)
]


class AddressInput(BaseModel):
    """A US shipping address. Letters, digits and `. , ' # / -` only; no markup or links."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    line1: Line
    line2: Line | None = None
    city: City
    region: Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
    postal_code: Annotated[str, Field(pattern=r"^\d{5}(-\d{4})?$")]
    country: Literal["US"] = "US"


INSERT_DRAFT = """
INSERT INTO address_drafts (id, customer_id, line1, line2, city, region, postal_code, country)
VALUES ('AD-' || nextval('address_draft_ids'), %(customer_id)s, %(line1)s, %(line2)s, %(city)s,
        %(region)s, %(postal_code)s, %(country)s)
RETURNING id
"""


def create_draft(conn: psycopg.Connection, customer_id: str, address: AddressInput) -> str:
    """Store a validated address for this customer and return its draft ID."""
    row = conn.execute(
        INSERT_DRAFT, {"customer_id": customer_id, **address.model_dump()}
    ).fetchone()
    if row is None:
        raise RuntimeError("the address draft insert returned no ID")
    return str(row[0])
