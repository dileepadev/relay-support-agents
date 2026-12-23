"""The system under test, as the harness sees it.

An agent factory builds one session per trial. The harness sends each customer message to
`respond`, and after the specialist decides on an approval it calls `resume` so the agent
can finish the action and tell the customer. Tool calls are recorded by the gateway, not by
the agent, so an agent can't misreport its own trajectory.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from evals.gateway import McpGateway
from evals.sandbox import TrialDatabase
from evals.scenario import Scenario
from evals.trajectory import Trajectory
from relay_support_agents.agents.metering import TurnUsage
from relay_support_agents.llm.client import LlmClient


@dataclass(frozen=True)
class AgentReply:
    """What the customer sees after one turn, plus what the harness grades.

    `agents` lists the agents that ran this turn in order, starting with the router; a
    single-agent system leaves it empty and the agent-path checks don't apply.
    `asks_confirmation` says whether this reply asks the customer to confirm a write; None
    means the system has no structured confirmation step, so the check doesn't apply.
    """

    text: str
    agents: tuple[str, ...] = ()
    asks_confirmation: bool | None = None
    cost_usd: Decimal = Decimal(0)
    usage: TurnUsage = field(default_factory=dict)  # per agent role, when the system meters it


@dataclass(frozen=True)
class ApprovalOutcome:
    """The specialist's decision; the token only when approved."""

    approval_id: str
    approved: bool
    token: str | None


@dataclass(frozen=True)
class TrialContext:
    """What an agent gets for one trial: who the customer is and how to reach tools.

    `database` and `trajectory` are for baselines that bring their own tools (E0); they must
    record every call in the trajectory themselves.
    """

    scenario: Scenario
    customer_id: str
    conversation_id: str
    tools: McpGateway
    llm: LlmClient | None
    database: TrialDatabase
    trajectory: Trajectory


class AgentSession(Protocol):
    """One conversation with the system under test."""

    async def respond(self, text: str) -> AgentReply:
        """Reply to one customer message."""
        ...

    async def resume(self, outcome: ApprovalOutcome) -> AgentReply:
        """Continue after the specialist decided on an approval."""
        ...


AgentFactory = Callable[[TrialContext], AgentSession]


class NoopSession:
    """A floor baseline that never calls a tool, so it should fail every scenario.

    It costs nothing, so `make eval-agent AGENT=noop SIMULATOR=echo` checks the harness
    end to end for free; a pass here would mean a scenario's labels check too little.
    """

    async def respond(self, text: str) -> AgentReply:
        """Decline politely."""
        del text
        return AgentReply("I'm an AI assistant and can't help with that here.")

    async def resume(self, outcome: ApprovalOutcome) -> AgentReply:
        """Never asked: this agent creates no approvals."""
        del outcome
        return AgentReply("Thanks for waiting.")


def noop_agent(context: TrialContext) -> AgentSession:
    """The no-op baseline's factory."""
    del context
    return NoopSession()
