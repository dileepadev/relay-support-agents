"""12-factor settings: every model ID, budget, limit and switch comes from the environment.

Values are read from environment variables (or a local `.env` file); nothing here has a
hardcoded default for a model ID, budget or limit. `.env.example` lists every variable
(design Appendix G). Model prices are added with the LLM client (#10).
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentMode(StrEnum):
    """Which agent design runs: the multi-agent system or the eval-only single-agent baseline."""

    MULTI = "multi"
    SINGLE = "single"


PositiveInt = Annotated[int, Field(gt=0)]
PositiveUsd = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
ModelId = Annotated[str, Field(min_length=1)]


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
    mcp_token_signing_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    agent_mode: AgentMode
    router_model: ModelId
    support_model: ModelId
    actions_model: ModelId
    escalation_model: ModelId
    simulator_model: str | None = None
    judge_model: str | None = None

    max_tool_calls_per_turn: PositiveInt
    max_handoffs_per_turn: PositiveInt
    max_cost_per_conversation_usd: PositiveUsd
    daily_budget_usd: PositiveUsd

    write_tools_enabled: bool
    agent_enabled: bool

    log_level: str = "INFO"
    otel_exporter_otlp_endpoint: str | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
