"""Handoff logging and address drafts on Postgres, as the API's role (#26)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime

import psycopg
import pytest

from relay_support_agents.agents.contracts import RouteDecision
from relay_support_agents.agents.handoff import (
    HandoffRecord,
    HandoffRejection,
    check_action_request,
    contract_payload,
    record_handoff,
)
from relay_support_agents.agents.state import CaseState
from relay_support_agents.domain.address_drafts import AddressInput, create_draft
from relay_support_agents.domain.audit import read_chain, verify_chain
from tests.integration.conftest import DATABASE_URL

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


@pytest.fixture
def api(conn: psycopg.Connection, seeded: datetime, schema: str) -> Iterator[psycopg.Connection]:
    """CV-1 for C-101, and a connection as the API's role."""
    conn.execute(
        "INSERT INTO conversations (id, customer_id, agent_mode, status)"
        " VALUES ('CV-1', 'C-101', 'multi', 'active')"
    )
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL, autocommit=True, options=f"-csearch_path={schema}") as c:
        c.execute("SET ROLE relay_support_agents_api")
        yield c


def stored(conn: psycopg.Connection) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT contract, from_agent, to_agent, result, reject_reason, payload"
        " FROM handoffs ORDER BY id"
    ).fetchall()


def test_accepted_and_rejected_handoffs_are_both_recorded_and_audited(
    api: psycopg.Connection,
) -> None:
    state = CaseState(conversation_id="CV-1", customer_id="C-101")
    smuggled = {"action": "cancel_order", "order_id": "HP-10101", "reason": "late", "note": "x"}
    rejected = check_action_request(smuggled, state)
    assert rejected.rejection is HandoffRejection.INVALID_SCHEMA
    record_handoff(
        api,
        HandoffRecord("CV-1", 1, "support", "code", "ActionRequest", {}, rejected.rejection),
        now=NOW,
    )
    route = {"next": "support", "intent": "refund", "reason": "classified_intent"}
    record_handoff(
        api, HandoffRecord("CV-1", 1, "router", "support", "RouteDecision", route), now=NOW
    )

    rows = stored(api)
    assert [row[:5] for row in rows] == [
        ("ActionRequest", "support", "code", "rejected", "invalid_schema"),
        ("RouteDecision", "router", "support", "accepted", None),
    ]
    assert rows[0][5] == {}  # a rejected payload may hold free text, so none is kept
    chain = read_chain(api)
    assert [(r.entry.action, r.entry.result_code) for r in chain] == [
        ("handoff.ActionRequest", "invalid_schema"),
        ("handoff.RouteDecision", "accepted"),
    ]
    assert verify_chain(chain).ok


def test_a_validated_payload_is_stored_as_json(api: psycopg.Connection) -> None:
    decision = RouteDecision.model_validate_json(
        json.dumps({"next": "escalation", "intent": "human_requested", "reason": "human_requested"})
    )
    record = HandoffRecord(
        "CV-1", 2, "router", "escalation", "RouteDecision", contract_payload(decision)
    )
    record_handoff(api, record, now=NOW)
    assert stored(api)[0][5] == {
        "next": "escalation",
        "intent": "human_requested",
        "reason": "human_requested",
    }


def test_the_api_stores_a_validated_address_as_a_draft(api: psycopg.Connection) -> None:
    address = AddressInput(
        line1="40 Harbor Road", city="Portland", region="ME", postal_code="04101"
    )
    draft_id = create_draft(api, "C-101", address)
    assert draft_id.startswith("AD-")
    row = api.execute(
        "SELECT customer_id, line1, status FROM address_drafts WHERE id = %s", (draft_id,)
    ).fetchone()
    assert row == ("C-101", "40 Harbor Road", "pending")
