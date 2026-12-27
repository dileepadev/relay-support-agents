"""12-factor settings: every model ID, budget, limit and switch comes from the environment.

Values are read from environment variables (or a local `.env` file); nothing here has a
hardcoded default for a model ID, budget or limit. `.env.example` lists every variable
(design Appendix G). Model prices live in `config/pricing.yaml` (`PRICING_FILE`).
"""

from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentMode(StrEnum):
    """Which agent design runs: the multi-agent system or the eval-only single-agent baseline."""

    MULTI = "multi"
    SINGLE = "single"


class LlmMode(StrEnum):
    """How the LLM client reaches providers. Replay is free: it never calls a provider."""

    LIVE = "live"
    RECORD = "record"
    REPLAY = "replay"
    CACHED = "cached"  # replay when recorded, otherwise call and record (the CI eval gate)
    SCRIPTED = "scripted"  # demo and end-to-end test: per-persona scripts, no provider at all


PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
PositiveSeconds = Annotated[float, Field(gt=0)]
PositiveUsd = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
ModelId = Annotated[str, Field(min_length=1)]
ReasoningEffort = Literal["none", "low", "medium", "high"]


class Settings(BaseSettings):
    """Process settings. Construct once at startup and pass it down; never mutate it."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    database_url: PostgresDsn
    mcp_url: str
    # ES256 (#155): the agent API signs with the private key, the MCP server checks with the
    # public key; each process gets only its own (`make token-keys` makes a pair).
    mcp_token_private_key: SecretStr | None = None
    mcp_token_public_key: str | None = None
    mcp_rate_limit_per_minute: PositiveInt
    mcp_allowed_origins: tuple[str, ...] = ()
    # Host names the MCP server answers to besides localhost: its internal name in ECS.
    mcp_allowed_hosts: tuple[str, ...] = ()
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434/v1"
    # Ollama models sent a `reasoning_effort` ("none" turns thinking off); only ablation E8.
    ollama_reasoning: dict[str, ReasoningEffort] = {}

    agent_mode: AgentMode
    router_model: ModelId
    support_model: ModelId
    actions_model: ModelId
    escalation_model: ModelId
    simulator_model: str | None = None
    judge_model: str | None = None
    router_fallback_model: str | None = None
    support_fallback_model: str | None = None
    actions_fallback_model: str | None = None
    escalation_fallback_model: str | None = None

    llm_mode: LlmMode
    llm_timeout_seconds: PositiveSeconds
    llm_max_retries: NonNegativeInt
    llm_recordings_dir: Path = Path("evals/recordings")
    pricing_file: Path = Path("config/pricing.yaml")

    max_tool_calls_per_turn: PositiveInt
    max_tool_calls_per_conversation: PositiveInt
    max_handoffs_per_turn: PositiveInt
    max_cost_per_conversation_usd: PositiveUsd
    max_turn_seconds: PositiveSeconds
    approval_lead_minutes: PositiveInt
    context_compact_turns: PositiveInt
    context_compact_tokens: PositiveInt
    daily_budget_usd: PositiveUsd

    write_tools_enabled: bool
    agent_enabled: bool

    max_message_chars: PositiveInt
    chat_rate_limit_per_minute: PositiveInt
    injection_score_threshold: float = Field(gt=0, le=1)
    max_reply_chars: PositiveInt
    store_link_domains: tuple[str, ...] = ()

    log_level: str = "INFO"
    otel_exporter_otlp_endpoint: str | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None


class NotDeployableError(ValueError):
    """The settings select something that must never run in the deployed demo."""


def require_deployable(settings: Settings) -> None:
    """The deployed API calls this at startup: the single-agent baseline is eval-only (#29)."""
    if settings.agent_mode is AgentMode.SINGLE:
        raise NotDeployableError("AGENT_MODE=single is the eval-only E11 baseline; deploy multi")
