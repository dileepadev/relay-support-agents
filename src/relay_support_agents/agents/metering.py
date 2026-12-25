"""Tokens, cost and cache-hit rate per turn and agent role (design §8.10, §13).

`UsageMeter` wraps the chat model, so every agent built on it is metered without
knowing it. `take()` returns what was used since the last call; one meter belongs to
one conversation, and the conversation takes the usage at the end of each turn.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.llm.types import LlmRequest, LlmResponse, Role, Usage


@dataclass(frozen=True)
class RoleUsage:
    """One role's model calls: every prompt token (cached or not), cache reads, output, cost."""

    calls: int = 0
    prompt_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)

    @property
    def cache_hit_rate(self) -> float:
        """The share of prompt tokens read from the cache; 0 with no prompt tokens."""
        return self.cache_read_tokens / self.prompt_tokens if self.prompt_tokens else 0.0

    def add(self, usage: Usage, cost_usd: Decimal = Decimal(0)) -> "RoleUsage":
        return RoleUsage(
            self.calls + 1,
            self.prompt_tokens + usage.prompt_tokens,
            self.cache_read_tokens + usage.cache_read_tokens,
            self.output_tokens + usage.output_tokens,
            self.cost_usd + cost_usd,
        )

    def plus(self, other: "RoleUsage") -> "RoleUsage":
        return RoleUsage(
            self.calls + other.calls,
            self.prompt_tokens + other.prompt_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.output_tokens + other.output_tokens,
            self.cost_usd + other.cost_usd,
        )


TurnUsage = dict[str, RoleUsage]  # keyed by role value


def merge(left: TurnUsage, right: TurnUsage) -> TurnUsage:
    """Two usage tables added role by role."""
    merged = dict(left)
    for role, usage in right.items():
        merged[role] = merged.get(role, RoleUsage()).plus(usage)
    return merged


@dataclass
class UsageMeter:
    """A `ChatModel` that passes calls through and counts their usage per role."""

    inner: ChatModel
    pending: TurnUsage = field(default_factory=dict)

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        response = self.inner.complete(role, request)
        used = self.pending.get(role.value, RoleUsage())
        self.pending[role.value] = used.add(response.usage, response.cost_usd)
        return response

    def take(self) -> TurnUsage:
        """The usage since the last `take`, and a fresh count."""
        taken, self.pending = self.pending, {}
        return taken
