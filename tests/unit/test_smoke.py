"""The post-deploy smoke test's checks, against a fake API."""

import json
from collections.abc import Callable

import httpx
import pytest

from tests.smoke.run import chat_problems, handoff_problems, parse_events, smoke


def sse(*events: tuple[str, dict[str, object]]) -> str:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)


GOOD_TURN = sse(
    ("token", {"text": "Sure"}), ("confirmation_required", {}), ("done", {"agents": ["support"]})
)
GOOD_HANDOFF = sse(("handoff", {"ticket_id": "TK-1"}), ("done", {"agents": ["escalation"]}))


def fake_api(turn: str = GOOD_TURN, handoff: str = GOOD_HANDOFF, health: int = 200) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/healthz":
            return httpx.Response(health)
        if path == "/v1/conversations":
            return httpx.Response(200, json={"conversation_id": "CV-1", "session_token": "t"})
        if path.endswith("/handoff"):
            return httpx.Response(200, text=handoff)
        return httpx.Response(200, text=turn)

    return httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(handle))


def test_parse_events_decodes_each_block() -> None:
    assert parse_events(sse(("token", {"text": "Hi"}), ("done", {}))) == [
        ("token", {"text": "Hi"}),
        ("done", {}),
    ]


def test_a_healthy_deploy_passes() -> None:
    assert smoke(fake_api()) is True


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (sse(("error", {"text": "x"}), ("done", {"agents": []})), "error event"),
        (sse(("token", {"text": "Hi"})), "never sent done"),
        (
            sse(("token", {"text": "Down"}), ("done", {"agents": [], "offer_human": True})),
            "MCP server",
        ),
        (sse(("token", {"text": "Hi"}), ("done", {"agents": []})), "no agent ran"),
        (sse(("done", {"agents": ["support"]})), "neither text nor a card"),
    ],
)
def test_a_broken_chat_turn_is_caught(body: str, problem: str) -> None:
    assert any(problem in found for found in chat_problems(parse_events(body)))


def test_a_handoff_without_a_ticket_is_caught() -> None:
    problems = handoff_problems(parse_events(sse(("done", {"agents": []}))))
    assert problems == ["no ticket was opened"]


@pytest.mark.parametrize(
    "client",
    [
        lambda: fake_api(health=503),
        lambda: fake_api(turn=sse(("error", {"text": "x"}))),
        lambda: fake_api(handoff=sse(("done", {}))),
    ],
)
def test_any_failure_fails_the_smoke_test(client: Callable[[], httpx.Client]) -> None:
    assert smoke(client()) is False
