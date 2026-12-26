"""The Actions step as code, for ablation E12 (design §12.6, #59).

It does what the Actions agent's prompt asks, with no model: for a refund, check eligibility
with the request's values, then call the one write tool that matches the action with the
request's IDs, amount and reason. `WriteRules` fills in the idempotency key and the approval
token, as for the agent, and the tool guard checks the call against the confirmed request in
the same way. The orchestrator reads the result from the write tool's reply either way.

Only the evals build it (`evals/variants.py`); the app runs `ActionsLlmAgent`.
"""

from decimal import Decimal
from typing import Any

from relay_support_agents.agents.actions import WRITE_TOOL, WriteRules, action_key, result_from
from relay_support_agents.agents.contracts import ActionKind, ActionRequest, ActionResult
from relay_support_agents.agents.ports import ActionOutcome, AgentRun
from relay_support_agents.agents.tool_session import ToolSession

ELIGIBILITY_TOOL = "check_refund_eligibility"


def amount_text(request: ActionRequest) -> str | None:
    return None if request.amount is None else str(request.amount)


def write_arguments(request: ActionRequest) -> dict[str, Any]:
    """The write tool's arguments, copied from the confirmed request; nothing is chosen."""
    if request.action is ActionKind.REFUND:
        return {
            "order_id": request.order_id,
            "item_ids": list(request.item_ids),
            "amount": amount_text(request),
            "reason": request.reason.value,
        }
    if request.action is ActionKind.STORE_CREDIT:
        return {
            "order_id": request.order_id,
            "amount": amount_text(request),
            "reason": request.reason.value,
        }
    if request.action is ActionKind.UPDATE_ADDRESS:
        return {"order_id": request.order_id, "address_draft_id": request.address_draft_id}
    return {"order_id": request.order_id}


def eligibility_arguments(request: ActionRequest) -> dict[str, Any]:
    return {
        key: write_arguments(request)[key] for key in ("order_id", "item_ids", "amount", "reason")
    }


class ActionsCodeExecutor:
    """Executes one confirmed `ActionRequest` without a model; costs nothing."""

    async def run(
        self, run: AgentRun, request: ActionRequest, approval_token: str | None
    ) -> ActionOutcome:
        tools = WriteRules(run.tools, action_key(run.case, request), approval_token)
        if request.action is ActionKind.REFUND and approval_token is None:
            await tools.call(ELIGIBILITY_TOOL, eligibility_arguments(request))
        await tools.call(WRITE_TOOL[request.action], write_arguments(request))
        return ActionOutcome(self.result_of(run), Decimal(0))

    @staticmethod
    def result_of(run: AgentRun) -> ActionResult:
        """What the write tool said, so the orchestrator's cross-check agrees with it."""
        session = run.tools
        return result_from(session.last_write if isinstance(session, ToolSession) else None)
