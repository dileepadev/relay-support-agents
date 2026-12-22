"""Schema snapshot of the four handoff contracts (#26).

A contract change must be deliberate and must update the handoff guard and its tests
(AGENTS.md). To accept one, run `UPDATE_SNAPSHOTS=1 uv run pytest tests/contract` and commit
the snapshot; policies/PERMISSIONS.md must still describe it.
"""

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.agents.contracts import CONTRACTS

SNAPSHOT = Path(__file__).parent / "snapshots" / "handoff_contracts.json"


def free_text_fields(schema: dict[str, Any]) -> list[str]:
    """String fields with neither a pattern nor an enum: free text, which no contract may have."""
    found: list[str] = []
    defs = schema.get("$defs", {})

    def walk(node: dict[str, Any], path: str) -> None:
        if "$ref" in node:
            walk(defs[node["$ref"].split("/")[-1]], path)
        for key in ("anyOf", "allOf", "oneOf"):
            options = node.get(key, [])
            decimal = any(option.get("type") == "number" for option in options)
            for option in options:
                if not (decimal and option.get("type") == "string"):  # a decimal as a string
                    walk(option, path)
        if "items" in node:
            walk(node["items"], f"{path}[]")
        for name, child in node.get("properties", {}).items():
            walk(child, f"{path}.{name}")
        if node.get("type") == "string" and "pattern" not in node and "enum" not in node:
            found.append(path)

    walk(schema, schema["title"])
    return found


def contract_schemas() -> dict[str, Any]:
    return {model.__name__: model.model_json_schema() for model in CONTRACTS}


def test_the_contracts_match_the_snapshot() -> None:
    current = json.dumps(contract_schemas(), indent=2, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.write_text(current, encoding="utf-8")
    assert SNAPSHOT.read_text(encoding="utf-8") == current, (
        "A handoff contract changed. If that is deliberate, update the handoff guard and its "
        "tests, then run `UPDATE_SNAPSHOTS=1 uv run pytest tests/contract`."
    )


def test_no_contract_has_a_free_text_field() -> None:
    for name, schema in contract_schemas().items():
        assert free_text_fields(schema) == [], name
        assert schema["additionalProperties"] is False, name


def test_the_free_text_check_catches_a_plain_string() -> None:
    class Leaky(BaseModel):
        model_config = ConfigDict(extra="forbid")
        order_id: str = Field(pattern=r"^HP-\d{5}$")
        notes: list[str]

    assert free_text_fields(Leaky.model_json_schema()) == ["Leaky.notes[]"]
