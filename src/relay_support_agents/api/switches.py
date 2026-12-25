"""The kill switches as the API applies them: database flags, cached for 10 s (#45, FR9).

A lead's change reaches every turn that starts after the cache expires, so within 10 s on
any instance; the instance that made the change drops its cache at once. The daily budget
cap is read with the switches: once today's spend reaches `DAILY_BUDGET_USD`, the agents
stop as if their switch were off, and every turn opens a ticket in code instead.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from relay_support_agents.domain.switches import SwitchState
from relay_support_agents.mcp_server.services.tickets import EscalationReason

SWITCH_TTL = timedelta(seconds=10)


@dataclass(frozen=True)
class Effective:
    """What a turn runs with: the switches after the budget cap."""

    agent_enabled: bool
    write_tools_enabled: bool
    agents_off: EscalationReason | None
    over_budget: bool


def effective(state: SwitchState, budget_usd: Decimal) -> Effective:
    """The agent switch off wins (reason `other`); otherwise the cap (`budget_exhausted`)."""
    over = state.spent_today_usd >= budget_usd
    reason = None
    if not state.agent_enabled:
        reason = EscalationReason.OTHER
    elif over:
        reason = EscalationReason.BUDGET_EXHAUSTED
    return Effective(
        agent_enabled=reason is None,
        write_tools_enabled=state.write_tools_enabled,
        agents_off=reason,
        over_budget=over,
    )


class SwitchCache:
    """One instance's cached read of the switches; `read` runs in a worker thread."""

    def __init__(
        self,
        read: Callable[[], SwitchState],
        clock: Callable[[], datetime],
        ttl: timedelta = SWITCH_TTL,
    ) -> None:
        self._read = read
        self._clock = clock
        self._ttl = ttl
        self._cached: tuple[datetime, SwitchState] | None = None

    def current(self) -> SwitchState:
        """The cached state, or a fresh read once it is `ttl` old."""
        now = self._clock()
        if self._cached is None or now - self._cached[0] >= self._ttl:
            self._cached = (now, self._read())
        return self._cached[1]

    def invalidate(self) -> None:
        """Read again on the next turn (after this instance changed a switch)."""
        self._cached = None
