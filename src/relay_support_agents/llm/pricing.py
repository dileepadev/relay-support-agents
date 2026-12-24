"""Model prices from `config/pricing.yaml`, and the cost of a call from its `usage`."""

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from relay_support_agents.llm.types import Provider, Usage

PER_MILLION = Decimal(1_000_000)
UsdPerMillion = Decimal


class UnknownModelError(KeyError):
    """The model has no entry in the price table, so it can't be called or priced."""


class TokenPrices(BaseModel):
    """USD per million tokens, by kind of token."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input: UsdPerMillion = Field(ge=0)
    output: UsdPerMillion = Field(ge=0)
    cache_write_5m: UsdPerMillion = Field(ge=0)
    cache_write_1h: UsdPerMillion = Field(ge=0)
    cache_read: UsdPerMillion = Field(ge=0)


def token_prices(prices: TokenPrices) -> tuple[Decimal, ...]:
    """Every price of a tier."""
    return (
        prices.input,
        prices.output,
        prices.cache_write_5m,
        prices.cache_write_1h,
        prices.cache_read,
    )


class LongContextPrices(TokenPrices):
    """Prices that apply when the whole prompt is longer than `above_input_tokens`."""

    above_input_tokens: int = Field(gt=0)


class ModelPrice(TokenPrices):
    """One model's provider and prices."""

    provider: Provider
    long_context: LongContextPrices | None = None

    @model_validator(mode="after")
    def local_models_are_free(self) -> "ModelPrice":
        """A local model runs on the maintainer's machine; a price for it is a mistake."""
        if self.provider is Provider.OLLAMA:
            tiers: list[TokenPrices] = [self, *([self.long_context] if self.long_context else [])]
            if any(price != 0 for tier in tiers for price in token_prices(tier)):
                raise ValueError("a local (ollama) model must have every price at 0")
        return self

    def prices_for(self, usage: Usage) -> TokenPrices:
        """The prices that apply to this usage (long-context prices for long prompts)."""
        tier = self.long_context
        if tier is not None and usage.prompt_tokens > tier.above_input_tokens:
            return tier
        return self


class PriceTable(BaseModel):
    """Every callable model, with its provider and prices."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    checked: str
    source: str
    models: Mapping[str, ModelPrice]

    def get(self, model: str) -> ModelPrice:
        """The entry for `model`; raises `UnknownModelError` if it has none."""
        try:
            return self.models[model]
        except KeyError:
            raise UnknownModelError(model) from None

    def cost(self, model: str, usage: Usage) -> Decimal:
        """The exact USD cost of `usage` on `model` (thinking tokens are in output)."""
        prices = self.get(model).prices_for(usage)
        total = (
            usage.input_tokens * prices.input
            + usage.output_tokens * prices.output
            + usage.cache_write_5m_tokens * prices.cache_write_5m
            + usage.cache_write_1h_tokens * prices.cache_write_1h
            + usage.cache_read_tokens * prices.cache_read
        )
        return total / PER_MILLION


def load_price_table(path: Path) -> PriceTable:
    """Read and validate a price table file."""
    with path.open(encoding="utf-8") as handle:
        return PriceTable.model_validate(yaml.safe_load(handle))
