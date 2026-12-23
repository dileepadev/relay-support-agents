"""Budgets per turn and per conversation (design §8.4), all from settings."""

from dataclasses import dataclass
from decimal import Decimal

from relay_support_agents.agents.guards.tools import Limits
from relay_support_agents.config import Settings


@dataclass(frozen=True)
class Budgets:
    """Tool calls and switches (`tools`), handoffs per turn, money, and time per turn."""

    tools: Limits
    handoffs_per_turn: int
    cost_per_conversation: Decimal
    turn_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "Budgets":
        return cls(
            Limits.from_settings(settings),
            settings.max_handoffs_per_turn,
            settings.max_cost_per_conversation_usd,
            settings.max_turn_seconds,
        )
