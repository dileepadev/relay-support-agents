"""The LLM client: one `complete(role, request)` for every model call.

It picks the role's model from config, prices the call from `usage`, checks `stop_reason`
and falls back to the role's fallback model once on a refusal or a provider failure. The
fallback must use the same provider, because a conversation's earlier assistant turns
carry that provider's own content blocks.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from relay_support_agents.llm.pricing import PriceTable
from relay_support_agents.llm.transport import LlmProviderError, Transport
from relay_support_agents.llm.types import (
    JsonObject,
    LlmRequest,
    LlmResponse,
    ParsedResponse,
    Provider,
    Role,
    StopReason,
)
from relay_support_agents.observability.logging import get_logger
from relay_support_agents.observability.tracing import Observation, set_attributes, span

logger = get_logger(__name__)


class Adapter(Protocol):
    """Builds provider parameters and parses provider responses."""

    @property
    def provider(self) -> Provider: ...

    def build_params(self, model: str, request: LlmRequest) -> JsonObject: ...

    def parse(self, raw: JsonObject) -> ParsedResponse: ...


class LlmStopError(RuntimeError):
    """The model stopped in a way the caller can't use; `response` is the priced call."""

    def __init__(self, response: LlmResponse) -> None:
        super().__init__(f"{response.model} stopped with {response.stop_reason}")
        self.response = response


class LlmRefusalError(LlmStopError):
    """The model refused (`stop_reason` refusal) and no fallback answered."""


class LlmTruncatedError(LlmStopError):
    """The model hit `max_tokens` (or the context window) before finishing."""


class LlmUnexpectedStopError(LlmStopError):
    """Any other stop reason (for example `pause_turn`)."""


STOP_ERRORS: Mapping[StopReason, type[LlmStopError]] = {
    StopReason.REFUSAL: LlmRefusalError,
    StopReason.MAX_TOKENS: LlmTruncatedError,
    StopReason.OTHER: LlmUnexpectedStopError,
}


@dataclass(frozen=True)
class RoleModels:
    """A role's model and optional fallback model (IDs from config)."""

    primary: str
    fallback: str | None = None


@dataclass(frozen=True)
class Backend:
    """How calls to one provider are built and sent."""

    adapter: Adapter
    transport: Transport


class LlmClient:
    """Calls models by role. Construct once from config and pass it down."""

    def __init__(
        self,
        *,
        prices: PriceTable,
        roles: Mapping[Role, RoleModels],
        backends: Mapping[Provider, Backend],
    ) -> None:
        self._prices = prices
        self._roles = dict(roles)
        self._backends = dict(backends)
        for role, models in self._roles.items():
            self._check_role(role, models)

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        """Call the role's model; on a refusal or provider failure, its fallback once."""
        models = self._roles.get(role)
        if models is None:
            raise ValueError(f"no model is configured for role {role}")
        try:
            return self._call(role, models.primary, request, prior_cost=Decimal(0))
        except (LlmRefusalError, LlmProviderError) as error:
            if models.fallback is None or not may_fall_back(error):
                raise
            spent = error.response.cost_usd if isinstance(error, LlmStopError) else Decimal(0)
            logger.warning(
                "llm fallback",
                extra={"role": role, "model": models.primary, "fallback": models.fallback},
            )
            return self._call(role, models.fallback, request, prior_cost=spent)

    def _call(
        self, role: Role, model: str, request: LlmRequest, *, prior_cost: Decimal
    ) -> LlmResponse:
        backend = self._backends[self._prices.get(model).provider]
        attributes = request_attributes(role, model, backend.adapter.provider)
        with span(f"chat {model}", Observation.GENERATION, attributes) as call:
            raw = backend.transport(backend.adapter.build_params(model, request))
            parsed = backend.adapter.parse(raw)
            cost = self._prices.cost(model, parsed.usage)
            set_attributes(call, usage_attributes(parsed, cost))
        response = LlmResponse(
            role=role,
            provider=backend.adapter.provider,
            model=model,
            used_fallback=model != self._roles[role].primary,
            stop_reason=parsed.stop_reason,
            text=parsed.text,
            tool_calls=parsed.tool_calls,
            output=read_output(request, parsed),
            usage=parsed.usage,
            cost_usd=prior_cost + cost,
            assistant_turn=parsed.assistant_turn,
        )
        log_call(response, parsed.raw_stop_reason)
        error = STOP_ERRORS.get(response.stop_reason)
        if error is not None:
            raise error(response)
        return response

    def _check_role(self, role: Role, models: RoleModels) -> None:
        provider = self._prices.get(models.primary).provider
        if provider not in self._backends:
            raise ValueError(f"role {role}: no backend for provider {provider}")
        if models.fallback is not None and self._prices.get(models.fallback).provider != provider:
            raise ValueError(f"role {role}: the fallback model must use provider {provider}")


def may_fall_back(error: LlmRefusalError | LlmProviderError) -> bool:
    """Refusals and retryable provider failures may fall back; bad requests may not."""
    return isinstance(error, LlmRefusalError) or error.retryable


def read_output(request: LlmRequest, parsed: ParsedResponse) -> JsonObject | None:
    """The structured output, when the request asked for one and the model finished.

    Claude's structured output is always valid JSON. A local model told the schema in its
    prompt (#111) may wrap it in a code fence or break it: a fence is removed, and anything
    that still isn't a JSON object is no answer, which the caller handles as such.
    """
    if request.output_schema is None or parsed.stop_reason is not StopReason.END_TURN:
        return None
    text = parsed.text.strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        output = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("llm output is not JSON", extra={"role": parsed.model})
        return None
    return output if isinstance(output, dict) else None


def request_attributes(role: Role, model: str, provider: Provider) -> dict[str, object]:
    """GenAI attributes of a model call: which agent role asked which model."""
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider.value,
        "gen_ai.agent.name": role.value,
        "gen_ai.request.model": model,
    }


def usage_attributes(parsed: ParsedResponse, cost: Decimal) -> dict[str, object]:
    """Tokens and this call's own cost (Langfuse reads `gen_ai.usage.*`); never content."""
    usage = parsed.usage
    return {
        "gen_ai.response.model": parsed.model,
        "gen_ai.response.finish_reasons": [parsed.raw_stop_reason],
        "gen_ai.usage.input_tokens": usage.input_tokens,
        "gen_ai.usage.output_tokens": usage.output_tokens,
        "gen_ai.usage.cache_read_input_tokens": usage.cache_read_tokens,
        "gen_ai.usage.cost": cost,
    }


def log_call(response: LlmResponse, raw_stop_reason: str) -> None:
    """One log line per call: model, tokens and cost, never the content."""
    usage = response.usage
    logger.info(
        "llm call",
        extra={
            "role": response.role,
            "model": response.model,
            "stop_reason": raw_stop_reason,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "cache_write_tokens": usage.cache_write_5m_tokens + usage.cache_write_1h_tokens,
            "thinking_tokens": usage.thinking_tokens,
            "cost_usd": str(response.cost_usd),
        },
    )
