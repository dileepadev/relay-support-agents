"""Per-token sliding-window limits."""

from datetime import UTC, datetime, timedelta

import pytest

from relay_support_agents.mcp_server.ratelimit import RateLimiter

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def test_calls_beyond_the_limit_are_refused_until_the_window_slides() -> None:
    limiter = RateLimiter(limit=2)

    assert limiter.allow("t1", NOW)
    assert limiter.allow("t1", NOW + timedelta(seconds=10))
    assert not limiter.allow("t1", NOW + timedelta(seconds=59))
    assert limiter.allow("t1", NOW + timedelta(seconds=60))


def test_each_token_has_its_own_budget() -> None:
    limiter = RateLimiter(limit=1)

    assert limiter.allow("t1", NOW)
    assert limiter.allow("t2", NOW)
    assert not limiter.allow("t1", NOW)


def test_idle_tokens_are_forgotten() -> None:
    limiter = RateLimiter(limit=1)
    limiter.allow("old", NOW)

    limiter.allow("new", NOW + timedelta(minutes=11))

    assert set(limiter._calls) == {"new"}


def test_the_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(limit=0)
