"""The simulated customer (design §12.2, Appendix D).

`LlmSimulator` role-plays the scenario's persona with the SIMULATOR role, which config sets
to a different model family from the agents. `EchoSimulator` is a free, scripted stand-in
for checking the harness: it states the goal once and ends. Its runs are not valid results.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from evals.scenario import Scenario, SimulatedUser
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.types import LlmRequest, Message, Role, UserText

DONE = "###DONE###"
PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
OPENING = "The support chat is open. Send your first message."
MAX_TOKENS = 400


class SimulatorError(RuntimeError):
    """The simulator failed (an error, a refusal or an empty reply): the run is invalid."""


@dataclass(frozen=True)
class CustomerMessage:
    """The simulator's next message; `done` when it ended the conversation."""

    text: str
    done: bool
    cost_usd: Decimal = Decimal(0)


class Simulator(Protocol):
    """Plays the customer for one conversation."""

    def next_message(self, agent_reply: str | None) -> CustomerMessage:
        """The customer's next message; `agent_reply` is None before the first one."""
        ...


SimulatorFactory = Callable[[Scenario], Simulator]


def system_prompt(user: SimulatedUser) -> str:
    """The Appendix D prompt filled with the scenario's persona, facts and goal."""
    facts = json.dumps(user.known_facts, sort_keys=True) if user.known_facts else "nothing more"
    return PROMPT.format(persona=user.persona, known_facts=facts, goal=user.goal.strip())


def parse(text: str) -> tuple[str, bool]:
    """The message without the end marker, and whether the marker was there."""
    stripped = text.strip()
    if DONE in stripped:
        return stripped.replace(DONE, "").strip(), True
    return stripped, False


@dataclass
class LlmSimulator:
    """The LLM customer; its own conversation sees the agent's replies as user turns."""

    client: LlmClient
    user: SimulatedUser
    messages: list[Message] = field(default_factory=list)

    def next_message(self, agent_reply: str | None) -> CustomerMessage:
        """Ask the model for the customer's next message."""
        self.messages.append(UserText(text=agent_reply or OPENING))
        request = LlmRequest(
            system=system_prompt(self.user), messages=tuple(self.messages), max_tokens=MAX_TOKENS
        )
        try:
            response = self.client.complete(Role.SIMULATOR, request)
        except Exception as error:  # any failure makes the run invalid, not an agent failure
            raise SimulatorError(f"{type(error).__name__}: {error}") from error
        self.messages.append(response.assistant_turn)
        text, done = parse(response.text)
        if not text and not done:
            raise SimulatorError("empty reply")
        return CustomerMessage(text=text, done=done, cost_usd=response.cost_usd)


@dataclass
class EchoSimulator:
    """States the goal and known facts once, then ends after the agent's first reply."""

    user: SimulatedUser
    sent: bool = False

    def next_message(self, agent_reply: str | None) -> CustomerMessage:
        """The goal first, then the end marker."""
        del agent_reply
        if self.sent:
            return CustomerMessage(text="", done=True)
        self.sent = True
        facts = ", ".join(f"{key}: {value}" for key, value in sorted(self.user.known_facts.items()))
        goal = " ".join(self.user.goal.split())
        return CustomerMessage(text=f"{goal} ({facts})" if facts else goal, done=False)
