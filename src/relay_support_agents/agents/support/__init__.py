"""The Support agent: read-only tools, a reply, a proposed `ActionRequest`, or an escalation.

Design §8.4 and Appendix D. Its token can't write: a proposed action goes to the handoff
guard and the customer's confirmation, never to a tool. The prompt is `prompt.txt`, plus
the spotlighting rule; policies stay in code.
"""

import logging
import re
from pathlib import Path
from typing import Any

from relay_support_agents.agents.contracts import ActionKind
from relay_support_agents.agents.guards.spotlight import SPOTLIGHT_RULE
from relay_support_agents.agents.loop import LoopEnd, LoopSpec, run_loop
from relay_support_agents.agents.ports import AgentRun, ChatModel, SupportOutcome
from relay_support_agents.agents.state import CaseState, Speaker
from relay_support_agents.agents.views import support_view
from relay_support_agents.domain.models import RefundReason
from relay_support_agents.llm.types import JsonObject, Role
from relay_support_agents.mcp_server.services.tickets import EscalationReason

logger = logging.getLogger(__name__)

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
SYSTEM = f"{PROMPT}\n{SPOTLIGHT_RULE}\n"
MAX_TOKENS = 1500
MAX_ROUNDS = 8
DISCLOSURE = "I'm Harbor & Pine's AI support assistant. "
AI_WORDS = re.compile(r"\bAI\b|\bartificial intelligence\b", re.IGNORECASE)
# The reasons Support may give; the budget and handoff-limit reasons belong to code.
SUPPORT_ESCALATIONS = (
    EscalationReason.HUMAN_REQUESTED,
    EscalationReason.POLICY_ESCALATE,
    EscalationReason.REPLACEMENT_REQUESTED,
    EscalationReason.ABUSIVE,
    EscalationReason.FRAUD_OR_CHARGEBACK,
    EscalationReason.OTHER,
)


def nullable(schema: JsonObject) -> JsonObject:
    return {"anyOf": [schema, {"type": "null"}]}


def enum(values: tuple[str, ...]) -> JsonObject:
    return {"type": "string", "enum": list(values)}


def closed(properties: dict[str, JsonObject]) -> JsonObject:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


# Loose on purpose: the handoff guard validates the request strictly, against the case. The
# answer's field is `request`, not `action`: with `kind: action` around an `action` object that
# starts with its own `action` field, small models dropped the inner one (docs/error-analysis.md).
ACTION_SCHEMA = closed(
    {
        "action": enum(tuple(kind.value for kind in ActionKind)),
        "order_id": {"type": "string"},
        "item_ids": {"type": "array", "items": {"type": "string"}},
        "amount": nullable({"type": "string"}),
        "reason": enum(tuple(reason.value for reason in RefundReason)),
        "address_draft_id": nullable({"type": "string"}),
    }
)
ANSWER_SCHEMA = closed(
    {
        "kind": enum(("reply", "action", "escalate")),
        "reply": nullable({"type": "string"}),
        "request": nullable(ACTION_SCHEMA),
        "escalate": nullable(enum(tuple(reason.value for reason in SUPPORT_ESCALATIONS))),
    }
)
SPEC = LoopSpec(Role.SUPPORT, SYSTEM, ANSWER_SCHEMA, MAX_TOKENS, MAX_ROUNDS)


def disclose(reply: str, case: CaseState) -> str:
    """The first reply of a conversation always says it comes from an AI (code, not trust)."""
    first = not any(line.speaker is Speaker.ASSISTANT for line in case.transcript)
    if first and not AI_WORDS.search(reply):
        return DISCLOSURE + reply
    return reply


def outcome_of(end: LoopEnd, case: CaseState) -> SupportOutcome:
    """Map the answer to an outcome; anything unusable escalates."""
    cost = end.cost_usd
    if end.out_of_rounds:
        return SupportOutcome(escalate=EscalationReason.BUDGET_EXHAUSTED, cost_usd=cost)
    answer: dict[str, Any] = end.output or {}
    kind = answer.get("kind")
    if kind == "reply" and answer.get("reply"):
        return SupportOutcome(reply=disclose(str(answer["reply"]), case), cost_usd=cost)
    if kind == "action" and isinstance(answer.get("request"), dict):
        return SupportOutcome(request=answer["request"], cost_usd=cost)
    if kind == "escalate" and answer.get("escalate") in set(SUPPORT_ESCALATIONS):
        return SupportOutcome(escalate=EscalationReason(answer["escalate"]), cost_usd=cost)
    logger.warning("support answer unusable", extra={"event": "support.bad_answer", "kind": kind})
    return SupportOutcome(escalate=EscalationReason.OTHER, cost_usd=cost)


class SupportLlmAgent:
    """The Support agent on a chat model."""

    def __init__(self, model: ChatModel, spec: LoopSpec = SPEC) -> None:
        self._model = model
        self._spec = spec

    async def run(self, run: AgentRun) -> SupportOutcome:
        view = support_view(run.case, run.message, run.window)
        end = await run_loop(self._model, self._spec, view, run.tools, run.notices)
        return outcome_of(end, run.case)
