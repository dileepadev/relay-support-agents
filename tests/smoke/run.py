"""Post-deploy smoke test (#48, design §21): three conversations against a deployed API.

`uv run python tests/smoke/run.py https://api.relay.example.com` exits with status 1 when
the health check or any scenario fails; the deploy workflow then moves the services back to
their previous task definitions. Each scenario starts a conversation as a seeded demo persona:

1. C-101 asks for a refund under the limit;
2. C-104 reports a damaged lamp;
3. C-101 asks for a person, which must open a ticket.

The checks are about structure, not wording, so they hold for the configured models
(LLM_MODE=live: a few model calls per run) and for the free scripted demo alike. A chat turn
passes when it streams to `done`, an agent ran, it sent text or a card, and it sent neither
`error` nor the "order system unreachable" fallback.
"""

import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger("smoke")

TURN_TIMEOUT = httpx.Timeout(10.0, read=120.0)
SSE_HEADERS = {"Accept": "text/event-stream"}

Events = list[tuple[str, dict[str, Any]]]


@dataclass(frozen=True)
class Scenario:
    name: str
    persona: str
    message: str | None  # None: ask for a person instead of sending a message


SCENARIOS = (
    Scenario("refund under the limit", "C-101", "Please refund the blanket."),
    Scenario("damaged item", "C-104", "My lamp arrived broken."),
    Scenario("ask for a person", "C-101", None),
)


def parse_events(body: str) -> Events:
    """The SSE stream as (event, data) pairs; data is the decoded JSON object."""
    events: Events = []
    for block in body.split("\n\n"):
        name, data = "", ""
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = line.removeprefix("data: ")
        if name:
            events.append((name, json.loads(data) if data else {}))
    return events


def chat_problems(events: Events) -> list[str]:
    """What's wrong with a chat turn's stream; empty when it passed."""
    names = [name for name, _ in events]
    done = [data for name, data in events if name == "done"]
    problems = []
    if "error" in names:
        problems.append("the turn sent an error event")
    if not done:
        problems.append("the turn never sent done")
    elif done[-1].get("offer_human"):
        problems.append("the API couldn't reach the MCP server")
    elif not done[-1].get("agents"):
        problems.append("no agent ran")
    if "token" not in names and "confirmation_required" not in names:
        problems.append("the turn sent neither text nor a card")
    return problems


def handoff_problems(events: Events) -> list[str]:
    names = [name for name, _ in events]
    problems = []
    if "error" in names:
        problems.append("the handoff sent an error event")
    if "done" not in names:
        problems.append("the handoff never sent done")
    if "handoff" not in names:
        problems.append("no ticket was opened")
    return problems


def run_scenario(client: httpx.Client, scenario: Scenario) -> list[str]:
    started = client.post("/v1/conversations", json={"persona": scenario.persona})
    if started.status_code != 200:
        return [f"starting the conversation returned {started.status_code}"]
    body = started.json()
    path = f"/v1/conversations/{body['conversation_id']}"
    headers = {**SSE_HEADERS, "Authorization": f"Bearer {body['session_token']}"}
    check: Callable[[Events], list[str]]
    if scenario.message is None:
        turn = client.post(f"{path}/handoff", headers=headers, timeout=TURN_TIMEOUT)
        check = handoff_problems
    else:
        turn = client.post(
            f"{path}/messages",
            json={"text": scenario.message},
            headers=headers,
            timeout=TURN_TIMEOUT,
        )
        check = chat_problems
    if turn.status_code != 200:
        return [f"the turn returned {turn.status_code}"]
    return check(parse_events(turn.text))


def smoke(client: httpx.Client) -> bool:
    """Run the health check, then every scenario; True when all of them passed."""
    health = client.get("/healthz")
    if health.status_code != 200:
        logger.error("health check returned %s", health.status_code)
        return False
    passed = True
    for scenario in SCENARIOS:
        problems = run_scenario(client, scenario)
        if problems:
            passed = False
            logger.error("FAIL %s: %s", scenario.name, "; ".join(problems))
        else:
            logger.info("PASS %s", scenario.name)
    return passed


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(argv) != 2:
        logger.error("usage: run.py API_URL")
        return 2
    with httpx.Client(base_url=argv[1].rstrip("/"), timeout=10.0) as client:
        return 0 if smoke(client) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
