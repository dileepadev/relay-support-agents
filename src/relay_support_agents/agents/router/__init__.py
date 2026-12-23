"""The Router: classifies one message into a `RouteDecision` (design §8.4, Appendix D).

It has no tools and can only answer `support` or `escalation`: no path leads from the
Router to the Actions agent. If it fails, the case goes to escalation.
"""

import logging
from decimal import Decimal
from pathlib import Path

import anyio
from pydantic import ValidationError

from relay_support_agents.agents.contracts import Intent, NextAgent, RouteDecision, RouteReason
from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.views import router_view
from relay_support_agents.llm.client import LlmStopError
from relay_support_agents.llm.transport import LlmProviderError
from relay_support_agents.llm.types import LlmRequest, Role, UserText

logger = logging.getLogger(__name__)

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
SCHEMA = RouteDecision.model_json_schema()
MAX_TOKENS = 400
STUCK = RouteDecision(next=NextAgent.ESCALATION, intent=Intent.OTHER, reason=RouteReason.STUCK)


def router_request(case: CaseState, message: str) -> LlmRequest:
    return LlmRequest(
        system=PROMPT,
        messages=(UserText(text=router_view(case, message)),),
        max_tokens=MAX_TOKENS,
        output_schema=SCHEMA,
        effort="low",
    )


async def route(model: ChatModel, case: CaseState, message: str) -> tuple[RouteDecision, Decimal]:
    """Classify the message; on any model failure or invalid output, escalate."""
    request = router_request(case, message)
    try:
        response = await anyio.to_thread.run_sync(model.complete, Role.ROUTER, request)
    except (LlmStopError, LlmProviderError) as error:
        failure = type(error).__name__
        logger.warning("router failed", extra={"event": "router.failed", "error": failure})
        return STUCK, Decimal(0)
    try:
        return RouteDecision.model_validate_json(response.text), response.cost_usd
    except ValidationError:
        logger.warning("router output invalid", extra={"event": "router.invalid_output"})
        return STUCK, response.cost_usd
