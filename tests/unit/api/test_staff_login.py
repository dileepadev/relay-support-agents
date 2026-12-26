"""Staff sign-in is rate-limited per username (#143, threat model residual risk 2)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import cast

import anyio
import httpx
from pydantic import SecretStr

from relay_support_agents.api.app import ApiDeps, build_api
from relay_support_agents.api.runtime import Runtime
from relay_support_agents.api.sessions import SessionTokens, hash_password
from relay_support_agents.api.settings import ApiSettings
from relay_support_agents.domain.policy import ApprovalLifetimes

PASSWORD = "correct horse battery staple"  # synthetic test credential
LIMIT = 3


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def api(clock: Callable[[], datetime]) -> httpx.AsyncClient:
    settings = ApiSettings(
        api_session_key=SecretStr("k" * 40),
        staff_accounts={"sam": hash_password(PASSWORD), "lee": hash_password(PASSWORD)},
        staff_login_attempts_per_minute=LIMIT,
    )
    deps = ApiDeps(
        runtime=cast(Runtime, None),  # signing in never touches the runtime
        sessions=SessionTokens(settings.api_session_key, 60),
        api=settings,
        lifetimes=cast(ApprovalLifetimes, None),
        lead_minutes=30,
        listen_url="",
        injection_threshold=0.6,
        clock=clock,
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=build_api(deps)), base_url="http://api"
    )


async def sign_in(http: httpx.AsyncClient, username: str, password: str = PASSWORD) -> int:
    body = {"username": username, "password": password}
    return (await http.post("/v1/staff/session", json=body)).status_code


def test_attempts_past_the_limit_get_429_even_with_the_right_password() -> None:
    async def run() -> None:
        async with api(Clock()) as http:
            codes = [await sign_in(http, "sam", "guess") for _ in range(LIMIT)]
            assert codes == [401] * LIMIT
            assert await sign_in(http, "sam") == 429

    anyio.run(run)


def test_the_limit_is_per_username_and_lifts_after_a_minute() -> None:
    async def run() -> None:
        clock = Clock()
        async with api(clock) as http:
            for _ in range(LIMIT):
                await sign_in(http, "sam", "guess")
            assert await sign_in(http, "sam") == 429
            assert await sign_in(http, "lee") == 200
            clock.now += timedelta(minutes=1)
            assert await sign_in(http, "sam") == 200

    anyio.run(run)
