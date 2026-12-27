"""The agent API's parts without a database: sessions, events, activity, scripts (#28)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from pydantic import SecretStr

from relay_support_agents.agents.contracts import ActionRequest, ActionResult, ResultStatus
from relay_support_agents.agents.conversation import TurnReply
from relay_support_agents.agents.state import CaseState, PendingAction
from relay_support_agents.api.activity import describe
from relay_support_agents.api.events import Before, action_id, card, tokens, turn_events
from relay_support_agents.api.notify import LastTurn, Resolved, already_resolved, parse
from relay_support_agents.api.runtime import mcp_unreachable
from relay_support_agents.api.sessions import (
    Kind,
    Principal,
    SessionError,
    SessionTokens,
    check_password,
    hash_password,
)
from relay_support_agents.llm.scripted import ScriptedChatModel, load_script, script_for
from relay_support_agents.llm.transport import LlmProviderError
from relay_support_agents.llm.types import LlmRequest, Role, UserText
from relay_support_agents.mcp_server.auth import AgentName

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
KEY = SecretStr("s" * 40)
SCRIPTS = Path(__file__).parents[3] / "config" / "scripted"
REQUEST = ActionRequest.model_validate_json(
    '{"action": "refund", "order_id": "HP-10101", "item_ids": ["OI-1"], '
    '"amount": "24.00", "reason": "changed_mind"}'
)


# --- sessions --------------------------------------------------------------------------------


def test_a_session_round_trips_and_carries_its_conversation() -> None:
    sessions = SessionTokens(KEY, 60)
    who = Principal(Kind.CUSTOMER, "C-101", "CV-1")
    assert sessions.verify(sessions.mint(who, datetime.now(UTC))) == who


@pytest.mark.parametrize(
    "token",
    [
        SessionTokens(SecretStr("x" * 40), 60).mint(
            Principal(Kind.STAFF, "sam"), datetime.now(UTC)
        ),
        SessionTokens(KEY, 1).mint(
            Principal(Kind.STAFF, "sam"), datetime.now(UTC) - timedelta(hours=1)
        ),
        "not-a-token",
    ],
    ids=["other key", "expired", "garbage"],
)
def test_bad_sessions_are_refused(token: str) -> None:
    with pytest.raises(SessionError):
        SessionTokens(KEY, 60).verify(token)


def test_passwords_are_checked_against_scrypt_hashes() -> None:
    stored = hash_password("synthetic-password")
    assert stored.startswith("scrypt$")
    assert check_password(stored, "synthetic-password")
    assert not check_password(stored, "wrong")
    assert not check_password(None, "anything")  # unknown user: still hashed, still refused


# --- events ----------------------------------------------------------------------------------


def case_with_card() -> CaseState:
    return CaseState(conversation_id="CV-1", customer_id="C-101").model_copy(
        update={"pending_action": PendingAction(request=REQUEST)}
    )


def test_the_reply_streams_as_word_deltas() -> None:
    assert "".join(e.data["text"] for e in tokens("Your refund is on its way.")) == (
        "Your refund is on its way."
    )
    assert tokens("") == []


def test_the_card_comes_from_the_held_request_with_a_stable_id() -> None:
    shown = card(case_with_card())
    assert shown is not None
    assert shown.data["action_id"] == action_id("CV-1", REQUEST)
    assert shown.data["amount"] == "24.00"
    assert action_id("CV-2", REQUEST) != shown.data["action_id"]
    confirmed = case_with_card().model_copy(
        update={"pending_action": PendingAction(request=REQUEST, confirmed=True)}
    )
    assert card(confirmed) is None


def reply(result: ActionResult | None, *, asks: bool = False) -> TurnReply:
    return TurnReply("Done.", ("actions",), asks, Decimal(0), result=result)


def test_turn_events_add_receipts_approvals_and_handoffs() -> None:
    case = CaseState(conversation_id="CV-1", customer_id="C-101")
    done = ActionResult(status=ResultStatus.COMPLETED, reference="RF-1")
    names = [e.name for e in turn_events(reply(done), case, Before(None), 30)]
    assert names == ["token", "receipt"]
    waiting = ActionResult(status=ResultStatus.NEEDS_APPROVAL, reference="AP-7")
    [*_, pending] = turn_events(reply(waiting), case, Before(None), 30)
    assert pending.data == {"approval_id": "AP-7", "expected_wait_minutes": 30}
    ticketed = case.model_copy(update={"ticket_id": "TK-1", "escalated": True})
    assert turn_events(reply(None), ticketed, Before(None), 30)[-1].name == "handoff"
    assert all(e.name != "handoff" for e in turn_events(reply(None), ticketed, Before("TK-1"), 30))
    asked = turn_events(reply(None, asks=True), case_with_card(), Before(None), 30)
    assert asked[-1].name == "confirmation_required"


def test_events_encode_as_server_sent_events() -> None:
    [event] = tokens("Hi")
    assert event.encode() == 'event: token\ndata: {"text": "Hi"}\n\n'


def test_tool_activity_names_the_agent_and_never_the_arguments() -> None:
    assert describe(AgentName.SUPPORT, "get_order") == "Support: checking your order…"
    assert describe(AgentName.ACTIONS, "made_up") == "Actions: working on it…"


def test_notifications_parse_or_are_ignored() -> None:
    resolved = Resolved("CV-1", "AP-1", True, "Done.", "RF-1")
    assert parse('{"conversation_id": "CV-1", "approval_id": "AP-1", "approved": true, '
                 '"reply": "Done.", "reference": "RF-1"}') == resolved  # fmt: skip
    assert parse("not json") is None
    assert parse('{"unexpected": 1}') is None


def approval_row(status: str, conversation_id: str = "CV-1") -> dict[str, str]:
    return {"conversation_id": conversation_id, "status": status}


DECISION_TURN = LastTurn("AP-1", "Done. Your request went through (reference RF-1).", "RF-1")


@pytest.mark.parametrize(
    ("row", "status"),
    [
        (None, "active"),  # no such approval
        (approval_row("approved", "CV-2"), "active"),  # another conversation's approval
        (approval_row("pending"), "waiting_approval"),  # not decided yet
        (approval_row("expired"), "active"),  # no specialist decided it
        (approval_row("approved"), "waiting_approval"),  # its turn may still be running
        (approval_row("approved"), None),  # the conversation is gone
    ],
)
def test_nothing_is_replayed_while_the_outcome_can_still_arrive(
    row: dict[str, str] | None, status: str | None
) -> None:
    assert already_resolved("CV-1", "AP-1", row, status, DECISION_TURN) is None


@pytest.mark.parametrize(("status", "approved"), [("approved", True), ("used", True),
                                                  ("rejected", False)])  # fmt: skip
def test_a_missed_decision_is_replayed_from_its_saved_turn(status: str, approved: bool) -> None:
    replayed = already_resolved("CV-1", "AP-1", approval_row(status), "active", DECISION_TURN)
    assert replayed == Resolved("CV-1", "AP-1", approved, DECISION_TURN.reply, "RF-1")


def test_a_later_turn_is_never_replayed_as_the_decision() -> None:
    later = LastTurn(None, "Your order shipped yesterday.", None)
    replayed = already_resolved("CV-1", "AP-1", approval_row("used"), "active", later)
    assert replayed == Resolved("CV-1", "AP-1", True, "", None)
    assert already_resolved("CV-1", "AP-1", approval_row("used"), "escalated", None) == replayed


# --- scripted model --------------------------------------------------------------------------


def request() -> LlmRequest:
    return LlmRequest(system="s", messages=(UserText(text="hi"),), max_tokens=10)


def test_the_demo_scripts_load_and_play_in_order_at_no_cost() -> None:
    model = script_for(SCRIPTS, "C-101")
    first = model.complete(Role.ROUTER, request())
    assert first.cost_usd == Decimal(0)
    assert '"next": "support"' in first.text
    lookup = model.complete(Role.SUPPORT, request())
    assert [c.name for c in lookup.tool_calls] == ["get_order", "check_refund_eligibility"]
    action = model.complete(Role.SUPPORT, request())
    assert action.output is not None
    assert action.output["kind"] == "action"


def test_a_script_that_runs_out_fails_like_a_provider() -> None:
    model = ScriptedChatModel({})
    with pytest.raises(LlmProviderError):
        model.complete(Role.ROUTER, request())
    assert script_for(SCRIPTS, "C-999").script == {}


@pytest.mark.parametrize("persona", ["C-101", "C-104"])
def test_every_demo_script_parses(persona: str) -> None:
    assert load_script(SCRIPTS / f"{persona}.yaml")


def test_an_mcp_outage_is_told_apart_from_other_failures() -> None:
    request = httpx2.Request("POST", "http://mcp/mcp")
    refused = httpx2.ConnectError("connection refused", request=request)
    wrapped = RuntimeError("tool call failed")
    wrapped.__cause__ = refused

    assert mcp_unreachable(refused)
    assert mcp_unreachable(BaseExceptionGroup("task group", [refused]))
    assert mcp_unreachable(wrapped)
    assert not mcp_unreachable(ValueError("a bug"))
    assert not mcp_unreachable(ExceptionGroup("task group", [ValueError("a bug")]))
