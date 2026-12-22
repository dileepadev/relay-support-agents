"""Per-token rate limits: a sliding window of call times for each token ID.

In memory, so each MCP server process counts on its own; with several instances the
effective limit is per instance. Tokens live at most 5 minutes, so old keys are dropped.
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

WINDOW = timedelta(minutes=1)
FORGET_AFTER = timedelta(minutes=10)


@dataclass
class RateLimiter:
    """Allows at most `limit` calls per token in any one-minute window."""

    limit: int
    _calls: dict[str, deque[datetime]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.limit <= 0:
            raise ValueError("the limit must be positive")

    def allow(self, token_id: str, now: datetime) -> bool:
        """Record a call and say whether it is within the limit."""
        self._forget(now)
        calls = self._calls.setdefault(token_id, deque())
        while calls and now - calls[0] >= WINDOW:
            calls.popleft()
        if len(calls) >= self.limit:
            return False
        calls.append(now)
        return True

    def _forget(self, now: datetime) -> None:
        stale = [
            key for key, calls in self._calls.items() if not calls or now - calls[-1] > FORGET_AFTER
        ]
        for key in stale:
            del self._calls[key]
