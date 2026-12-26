"""Build the `LlmClient` from `Settings`: models per role, prices, and the transport mode."""

from collections.abc import Mapping

import anthropic
import openai

from relay_support_agents.config import LlmMode, Settings
from relay_support_agents.llm.anthropic_adapter import AnthropicAdapter
from relay_support_agents.llm.client import Adapter, Backend, LlmClient, RoleModels
from relay_support_agents.llm.openai_adapter import OpenAiAdapter
from relay_support_agents.llm.pricing import load_price_table
from relay_support_agents.llm.transport import (
    AnthropicTransport,
    CachingTransport,
    OpenAiTransport,
    RecordingTransport,
    ReplayTransport,
    Transport,
)
from relay_support_agents.llm.types import Provider, Role


def build_llm_client(settings: Settings) -> LlmClient:
    """The client for these settings. In replay mode it never calls a provider."""
    prices = load_price_table(settings.pricing_file)
    roles = role_models(settings)
    providers = {prices.get(models.primary).provider for models in roles.values()}
    backends = {
        provider: Backend(
            adapter=adapter_for(provider, settings.ollama_reasoning),
            transport=transport_for(settings, provider),
        )
        for provider in providers
    }
    return LlmClient(prices=prices, roles=roles, backends=backends)


def role_models(settings: Settings) -> Mapping[Role, RoleModels]:
    """Each configured role's model and fallback; the simulator and judge are optional."""
    # An empty `*_FALLBACK_MODEL=` line, as in `.env.example`, means no fallback.
    roles = {
        Role.ROUTER: RoleModels(settings.router_model, settings.router_fallback_model or None),
        Role.SUPPORT: RoleModels(settings.support_model, settings.support_fallback_model or None),
        Role.ACTIONS: RoleModels(settings.actions_model, settings.actions_fallback_model or None),
        Role.ESCALATION: RoleModels(
            settings.escalation_model, settings.escalation_fallback_model or None
        ),
    }
    if settings.simulator_model:
        roles[Role.SIMULATOR] = RoleModels(settings.simulator_model)
    if settings.judge_model:
        roles[Role.JUDGE] = RoleModels(settings.judge_model)
    return roles


def adapter_for(provider: Provider, reasoning: Mapping[str, str] | None = None) -> Adapter:
    """The adapter for a provider; `reasoning` is `OLLAMA_REASONING`, for local models only."""
    if provider is Provider.ANTHROPIC:
        return AnthropicAdapter()
    return OpenAiAdapter(provider=provider, reasoning=dict(reasoning or {}))


def transport_for(settings: Settings, provider: Provider) -> Transport:
    """Replay, record, cached or live, as `LLM_MODE` says."""
    if settings.llm_mode is LlmMode.REPLAY:
        return ReplayTransport(provider=provider, directory=settings.llm_recordings_dir)
    if settings.llm_mode is LlmMode.SCRIPTED:  # never fall through to a paid live client
        raise ValueError("LLM_MODE=scripted plays per-persona scripts; it has no LLM client")
    live = live_transport(settings, provider)
    if settings.llm_mode is LlmMode.RECORD:
        return RecordingTransport(
            inner=live, provider=provider, directory=settings.llm_recordings_dir
        )
    if settings.llm_mode is LlmMode.CACHED:
        return CachingTransport(
            inner=live, provider=provider, directory=settings.llm_recordings_dir
        )
    return live


def live_transport(settings: Settings, provider: Provider) -> Transport:
    """A live SDK client with the configured timeout and retries (backoff and jitter)."""
    timeout, retries = settings.llm_timeout_seconds, settings.llm_max_retries
    if provider is Provider.ANTHROPIC:
        key = settings.anthropic_api_key
        return AnthropicTransport(
            anthropic.Anthropic(
                api_key=key.get_secret_value() if key else None,
                timeout=timeout,
                max_retries=retries,
            )
        )
    if provider is Provider.OLLAMA:  # a local server: no key, and no price (pricing.py)
        return OpenAiTransport(
            openai.OpenAI(
                base_url=settings.ollama_base_url,
                api_key="ollama",
                timeout=timeout,
                max_retries=retries,
            ),
            provider=provider,
        )
    openai_key = settings.openai_api_key
    return OpenAiTransport(
        openai.OpenAI(
            api_key=openai_key.get_secret_value() if openai_key else None,
            timeout=timeout,
            max_retries=retries,
        )
    )
