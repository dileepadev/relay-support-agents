"""Prices come from config, and cost matches a hand calculation from `usage`."""

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from relay_support_agents.llm.pricing import ModelPrice, UnknownModelError, load_price_table
from relay_support_agents.llm.types import Provider, Usage

ROOT = Path(__file__).parents[3]
PRICES = load_price_table(ROOT / "config" / "pricing.yaml")


def test_every_default_agent_model_has_a_price() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    pairs = [line.split("#", 1)[0].split("=", 1) for line in lines if "=" in line]
    defaults = {value.strip() for name, value in pairs if name.endswith("_MODEL") and value.strip()}

    assert defaults
    for model in defaults:
        assert PRICES.get(model).provider is Provider.ANTHROPIC


def test_cost_matches_a_hand_calculation() -> None:
    usage = Usage(
        input_tokens=2_500,
        output_tokens=400,
        cache_read_tokens=3_500,
        cache_write_5m_tokens=1_000,
        cache_write_1h_tokens=200,
        thinking_tokens=150,
    )
    # Opus 5.5: 2,500 x $4 + 400 x $20 + 3,500 x $0.20 + 1,000 x $5 + 200 x $8, per million.
    # Thinking tokens are already inside the 400 output tokens, so they add nothing.
    expected = Decimal("0.0253")

    assert PRICES.cost("claude-opus-5-5", usage) == expected


@pytest.mark.parametrize(
    ("input_tokens", "expected"),
    [
        (100_000, Decimal("0.0105")),  # 100,000 x $0.10 + 1,000 x $0.50: the short tier
        (100_001, Decimal("0.0525005")),  # 100,001 x $0.50 + 1,000 x $2.50: the long tier
    ],
)
def test_long_prompts_use_long_context_prices(input_tokens: int, expected: Decimal) -> None:
    usage = Usage(input_tokens=input_tokens, output_tokens=1_000)

    assert PRICES.cost("claude-haiku-5-5", usage) == expected


def test_cache_tokens_count_toward_the_long_context_threshold() -> None:
    usage = Usage(input_tokens=1, output_tokens=0, cache_read_tokens=100_000)

    # 1 x $0.50 + 100,000 x $0.05 (long-tier cache read), per million.
    assert PRICES.cost("claude-haiku-5-5", usage) == Decimal("0.0050005")


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(UnknownModelError):
        PRICES.cost("not-a-priced-model", Usage(input_tokens=1, output_tokens=1))


def test_local_models_in_the_table_are_free() -> None:
    local = [m for m, price in PRICES.models.items() if price.provider is Provider.OLLAMA]
    usage = Usage(input_tokens=10_000, output_tokens=2_000, cache_read_tokens=5_000)

    assert local
    for model in local:
        assert PRICES.cost(model, usage) == 0


@pytest.mark.parametrize("field", ["input", "output", "cache_read"])
def test_a_local_model_with_a_price_is_refused(field: str) -> None:
    prices = {"input": "0", "output": "0", "cache_write_5m": "0", "cache_write_1h": "0"}
    prices["cache_read"] = "0"
    prices[field] = "0.01"

    with pytest.raises(ValidationError, match="local"):
        ModelPrice.model_validate({"provider": "ollama", **prices})
