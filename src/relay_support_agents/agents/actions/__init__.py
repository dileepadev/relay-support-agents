"""The Actions agent: executes one confirmed `ActionRequest` with write tools (design §8.4).

It sees only the request and facts code verified, never the customer's words. Code, not
the model, supplies the idempotency key (stable for the request, so a retry or a resumed
approval reuses it) and, after a specialist approves, the approval token; the model never
sees the token. The tool guard allows only writes that match the confirmed request.

The customer never sees this agent's text: the orchestrator derives the `ActionResult` from
the write tool's own reply and renders a templated receipt.
"""

import hashlib
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp_types import Tool

from relay_support_agents.agents.contracts import (
    ActionKind,
    ActionRequest,
    ActionResult,
    ResultStatus,
)
from relay_support_agents.agents.guards.spotlight import SPOTLIGHT_RULE
from relay_support_agents.agents.loop import LoopSpec, run_loop
from relay_support_agents.agents.mcp_client import ToolReply
from relay_support_agents.agents.ports import ActionOutcome, AgentRun, ChatModel, ToolCaller
from relay_support_agents.agents.state import CaseState
from relay_support_agents.domain.policy import ReasonCode
from relay_support_agents.llm.types import Role

logger = logging.getLogger(__name__)
REFERENCE = re.compile(r"(RF|AP|SC|TK|AD|SI)-\d+")
RULE = re.compile(r"R([1-9]|1[0-2])")
REASON_CODES = frozenset(code.value for code in ReasonCode)
EXPLAINED = frozenset({ResultStatus.DENIED, ResultStatus.ESCALATE})

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
SYSTEM = f"{PROMPT}\n{SPOTLIGHT_RULE}\n"
MAX_TOKENS = 1000
MAX_ROUNDS = 4
WRITE_TOOL = {
    ActionKind.REFUND: "request_refund",
    ActionKind.CANCEL_ORDER: "cancel_order",
    ActionKind.UPDATE_ADDRESS: "update_shipping_address",
    ActionKind.STORE_CREDIT: "issue_store_credit",
}
ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "status": {"type": "string", "enum": [s.value for s in ResultStatus]},
        "reference": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "rule_ids": {"type": "array", "items": {"type": "string"}},
        "reason_code": {
            "anyOf": [{"type": "string", "enum": [c.value for c in ReasonCode]}, {"type": "null"}]
        },
    },
    "required": ["status", "reference", "rule_ids", "reason_code"],
}
SPEC = LoopSpec(Role.ACTIONS, SYSTEM, ANSWER_SCHEMA, MAX_TOKENS, MAX_ROUNDS, effort="low")


def action_key(case: CaseState, request: ActionRequest) -> str:
    """Stable per conversation and request: a retry or a resumed approval reuses it."""
    body = json.dumps(request.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(f"{case.conversation_id}:{body}".encode()).hexdigest()[:40]


def actions_view(case: CaseState, request: ActionRequest, approved: bool) -> str:
    """The request and the verified eligibility fact; no conversation, no customer text."""
    body = json.dumps(request.model_dump(mode="json"), sort_keys=True)
    lines = ["Confirmed ActionRequest:", body]
    fact = case.eligibility
    if request.action is ActionKind.REFUND and fact is not None:
        items = ", ".join(sorted(fact.item_ids))
        lines.append(
            f"Latest eligibility check: {fact.order_id} ({items}), refundable {fact.refundable}."
        )
    if approved:
        lines.append("A specialist approved it. Call the write tool again with the same values.")
    return "\n".join(lines)


@dataclass(frozen=True)
class WriteRules:
    """Fills in what code owns on every write: the idempotency key and the approval token."""

    inner: ToolCaller
    key: str
    token: str | None

    def definitions(self) -> tuple[Tool, ...]:
        return self.inner.definitions()

    async def call(self, name: str, arguments: Mapping[str, Any]) -> str:
        if name in WRITE_TOOL.values():
            arguments = {**arguments, "idempotency_key": self.key}
            if name == "request_refund":
                arguments = {k: v for k, v in arguments.items() if k != "approval_token"}
                if self.token is not None:
                    arguments["approval_token"] = self.token
        return await self.inner.call(name, arguments)


CODE_STATUS = {
    "OK": ResultStatus.COMPLETED,
    "NEEDS_APPROVAL": ResultStatus.NEEDS_APPROVAL,
    "NEEDS_SECURE_INPUT": ResultStatus.NEEDS_SECURE_INPUT,
    "POLICY_DENIED": ResultStatus.DENIED,
    "ESCALATE": ResultStatus.ESCALATE,
}
REFERENCE_KEYS = ("refund_id", "store_credit_id", "address_draft_id")
FAILED = ActionResult(status=ResultStatus.FAILED)


def reference_in(status: ResultStatus, data: Mapping[str, Any]) -> str | None:
    """The ID the customer can quote: the approval while it waits, else the record."""
    keys = ("approval_id",) if status is ResultStatus.NEEDS_APPROVAL else REFERENCE_KEYS
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and REFERENCE.fullmatch(value):
            return value
    return None


def result_from(write: tuple[str, ToolReply] | None) -> ActionResult:
    """The `ActionResult` from the write tool's own reply: code reads it, not the model."""
    if write is None:
        return FAILED
    _, reply = write
    status = CODE_STATUS.get(reply.code, ResultStatus.FAILED)
    data = reply.data
    rules = tuple(r for r in data.get("rule_ids", []) if isinstance(r, str) and RULE.fullmatch(r))
    code = data.get("reason_code")
    reason = ReasonCode(code) if code in REASON_CODES and status in EXPLAINED else None
    return ActionResult(
        status=status, reference=reference_in(status, data), rule_ids=rules, reason_code=reason
    )


def claimed(output: Mapping[str, Any] | None) -> ResultStatus | None:
    """What the model said happened, for the mismatch log only."""
    status = (output or {}).get("status")
    return ResultStatus(status) if status in {s.value for s in ResultStatus} else None


class ActionsLlmAgent:
    """The Actions agent on a chat model."""

    def __init__(self, model: ChatModel, spec: LoopSpec = SPEC) -> None:
        self._model = model
        self._spec = spec

    async def run(
        self, run: AgentRun, request: ActionRequest, approval_token: str | None
    ) -> ActionOutcome:
        view = actions_view(run.case, request, approved=approval_token is not None)
        tools = WriteRules(run.tools, action_key(run.case, request), approval_token)
        end = await run_loop(self._model, self._spec, view, tools)
        status = claimed(end.output)
        return ActionOutcome(ActionResult(status=status or ResultStatus.FAILED), end.cost_usd)
