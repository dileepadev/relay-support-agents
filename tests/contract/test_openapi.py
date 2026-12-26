"""OpenAPI contract snapshot of the agent API (#28).

The web app and any other client build against this contract. To accept a deliberate change,
run `UPDATE_SNAPSHOTS=1 uv run pytest tests/contract` and commit the snapshot.
"""

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from pydantic import SecretStr

from relay_support_agents.agents.wiring import Connect
from relay_support_agents.api.admin import AdminDeps
from relay_support_agents.api.app import ApiDeps, build_api
from relay_support_agents.api.runtime import Runtime
from relay_support_agents.api.sessions import SessionTokens
from relay_support_agents.api.settings import ApiSettings
from relay_support_agents.api.switches import SwitchCache
from relay_support_agents.domain.policy import ApprovalLifetimes

SNAPSHOT = Path(__file__).parent / "snapshots" / "openapi.json"


def contract() -> dict[str, Any]:
    api = ApiSettings(api_session_key=SecretStr("k" * 40))
    deps = ApiDeps(
        runtime=cast(Runtime, None),  # building the schema never touches the runtime
        sessions=SessionTokens(api.api_session_key, 60),
        api=api,
        lifetimes=cast(ApprovalLifetimes, None),
        lead_minutes=30,
        listen_url="",
        injection_threshold=0.6,
        admin=AdminDeps(  # the ops routes are part of the contract too
            connect=cast(Connect, None),
            switches=cast(SwitchCache, None),
            daily_budget_usd=Decimal(10),
        ),
    )
    return build_api(deps).openapi()


def test_the_openapi_contract_matches_the_snapshot() -> None:
    current = contract()
    if os.environ.get("UPDATE_SNAPSHOTS"):
        SNAPSHOT.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert current == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_every_route_in_the_design_is_in_the_contract() -> None:
    paths = contract()["paths"]
    expected = {
        ("post", "/v1/conversations"),
        ("get", "/v1/conversations/{conversation_id}"),
        ("post", "/v1/conversations/{conversation_id}/messages"),
        ("post", "/v1/conversations/{conversation_id}/handoff"),
        ("post", "/v1/conversations/{conversation_id}/confirmations/{action}"),
        ("post", "/v1/conversations/{conversation_id}/secure-input/{request_id}"),
        ("get", "/v1/approvals"),
        ("post", "/v1/approvals/{approval_id}/decision"),
        ("get", "/v1/audit"),
    }
    present = {(method, path) for path, methods in paths.items() for method in methods}
    assert expected <= present


def test_request_bodies_refuse_unknown_fields() -> None:
    schemas = contract()["components"]["schemas"]
    bodies = ["StartConversation", "SendMessage", "Confirmation", "SecureCode",
              "ApprovalDecision", "StaffLogin", "AddressForm"]  # fmt: skip
    for name in bodies:
        assert schemas[name].get("additionalProperties") is False, name
    assert "customer_id" not in json.dumps(schemas["StartConversation"])
