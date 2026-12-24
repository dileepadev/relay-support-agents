"""Rejection notices: fixed text for every guard code, never the model's words."""

from relay_support_agents.agents.contracts import ActionRequest
from relay_support_agents.agents.handoff import HandoffRejection
from relay_support_agents.agents.notices import REJECTION_HINTS, rejection_notice
from relay_support_agents.agents.tool_access import READ_TOOLS


def test_every_rejection_has_a_next_step() -> None:
    assert set(REJECTION_HINTS) == set(HandoffRejection)


def test_notice_names_the_code_then_the_step() -> None:
    notice = rejection_notice(HandoffRejection.NO_ELIGIBILITY_CHECK)
    assert notice.startswith("Your ActionRequest was rejected: no_eligibility_check. ")
    assert "check_refund_eligibility" in notice
    assert "POLICY_DENIED" in notice


def test_hints_name_only_read_tools_and_request_fields() -> None:
    known = set(READ_TOOLS) | set(ActionRequest.model_fields)
    for hint in REJECTION_HINTS.values():
        words = {word.strip(".,;:()") for word in hint.split()}
        named = {word for word in words if "_" in word and word.islower()}
        assert named <= known, named
