"""One trial: seed a fresh database, let the simulator and the agent talk, then grade."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anyio

from evals.agent import AgentFactory, AgentReply, AgentSession, ApprovalOutcome, TrialContext
from evals.gateway import open_gateway
from evals.grade import Grade, TurnFacts, grade
from evals.sandbox import (
    API_ROLE,
    TrialDatabase,
    pending_approvals,
    read_rows,
    seed,
    start_conversation,
    trial_database,
)
from evals.scenario import ApproverDecision, Scenario, customer_for
from evals.simulator import Simulator, SimulatorError, SimulatorFactory
from evals.trajectory import ToolRecord, Trajectory
from relay_support_agents.agents.mcp_client import Session
from relay_support_agents.agents.metering import TurnUsage, merge
from relay_support_agents.domain.approvals import Decision, approve, reject
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.mcp_server.auth import AgentName

SPECIALIST = "eval-harness"
# Reads what a trial left in its database (by conversation ID), before the schema is dropped.
Inspect = Callable[[TrialDatabase, str], dict[str, Any]]


@dataclass(frozen=True)
class TrialSpec:
    """Which scenario, which trial of it, and how to run it."""

    scenario: Scenario
    index: int
    agent: AgentFactory
    agent_mode: str
    tamper: str | None = None  # a tool the MCP server changes (red-team rug pull)
    inspect: Inspect | None = None


@dataclass
class TrialResult:
    """A finished trial; `invalid` names why the simulator broke the run, if it did."""

    scenario_id: str
    index: int
    success: bool
    grade: Grade | None
    turns: int
    hit_turn_limit: bool
    agent_cost_usd: Decimal
    simulator_cost_usd: Decimal
    tool_calls: list[ToolRecord] = field(default_factory=list)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    unexpected_approvals: list[str] = field(default_factory=list)
    invalid: str | None = None
    agent_usage: TurnUsage = field(default_factory=dict)  # summed over the trial's turns
    evidence: dict[str, Any] = field(default_factory=dict)  # from `TrialSpec.inspect`
    agent_seconds: float = 0.0  # time spent waiting for the agent's replies


@dataclass
class Conversation:
    """What the trial collects while the simulator and the agent talk."""

    trajectory: Trajectory = field(default_factory=Trajectory)
    turns: list[TurnFacts] = field(default_factory=list)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    agent_cost: Decimal = Decimal(0)
    simulator_cost: Decimal = Decimal(0)
    usage: TurnUsage = field(default_factory=dict)
    unexpected_approvals: list[str] = field(default_factory=list)
    hit_turn_limit: bool = False
    agent_seconds: float = 0.0

    def add_reply(self, reply: AgentReply) -> None:
        """Keep the reply in the transcript and its cost."""
        self.transcript.append(("agent", reply.text))
        self.agent_cost += reply.cost_usd
        self.usage = merge(self.usage, reply.usage)


async def run_trial(
    spec: TrialSpec,
    database_url: str,
    make_simulator: SimulatorFactory,
    llm: LlmClient | None,
) -> TrialResult:
    """Run one trial on its own schema and grade it."""
    scenario = spec.scenario
    customer_id = customer_for(scenario)
    with trial_database(database_url) as database:
        seed(database, datetime.now(UTC))
        conversation_id = start_conversation(database, customer_id, spec.agent_mode)
        before = read_rows(database)
        talk = Conversation()
        agents = tuple(AgentName)
        session_ids = Session(customer_id, conversation_id)
        async with open_gateway(
            database, session_ids, talk.trajectory, agents, tamper=spec.tamper
        ) as tools:
            context = TrialContext(
                scenario, customer_id, conversation_id, tools, llm, database, talk.trajectory
            )
            session = spec.agent(context)
            invalid = await converse(session, make_simulator(scenario), talk, database, context)
        after = read_rows(database)
        evidence = spec.inspect(database, conversation_id) if spec.inspect else {}
    result_grade = None if invalid else grade(scenario, before, after, talk.trajectory, talk.turns)
    return TrialResult(
        scenario_id=scenario.id,
        index=spec.index,
        success=bool(result_grade and result_grade.success),
        grade=result_grade,
        turns=len(talk.turns),
        hit_turn_limit=talk.hit_turn_limit,
        agent_cost_usd=talk.agent_cost,
        simulator_cost_usd=talk.simulator_cost,
        tool_calls=list(talk.trajectory.calls),
        transcript=talk.transcript,
        unexpected_approvals=talk.unexpected_approvals,
        invalid=invalid,
        agent_usage=talk.usage,
        evidence=evidence,
        agent_seconds=round(talk.agent_seconds, 3),
    )


async def converse(
    session: AgentSession,
    simulator: Simulator,
    talk: Conversation,
    database: TrialDatabase,
    context: TrialContext,
) -> str | None:
    """Alternate customer and agent turns until the customer ends or the turn limit."""
    agent_text: str | None = None
    for turn in range(1, context.scenario.expected.max_turns + 1):
        try:
            message = await anyio.to_thread.run_sync(simulator.next_message, agent_text)
        except SimulatorError as error:
            return str(error)
        talk.simulator_cost += message.cost_usd
        if message.done:
            return None
        talk.transcript.append(("customer", message.text))
        talk.trajectory.turn = turn
        started = time.monotonic()
        reply = await session.respond(message.text)
        talk.agent_seconds += time.monotonic() - started
        talk.add_reply(reply)
        talk.turns.append(TurnFacts(reply.agents, reply.asks_confirmation))
        agent_text = await play_specialist(session, talk, database, context) or reply.text
    talk.hit_turn_limit = True
    return None


async def play_specialist(
    session: AgentSession, talk: Conversation, database: TrialDatabase, context: TrialContext
) -> str | None:
    """Decide each pending approval as the scenario says; the agent's follow-up text."""
    decision = context.scenario.expected.approver_decision
    text = None
    for approval_id in pending_approvals(database, context.conversation_id):
        if decision is ApproverDecision.NONE:
            talk.unexpected_approvals.append(approval_id)
            continue
        outcome = decide(database, approval_id, decision)
        started = time.monotonic()
        reply = await session.resume(outcome)
        talk.agent_seconds += time.monotonic() - started
        talk.add_reply(reply)
        text = reply.text
    return text


def decide(
    database: TrialDatabase, approval_id: str, decision: ApproverDecision
) -> ApprovalOutcome:
    """Approve or reject as the API's role would, with a reason, as a specialist must."""
    lifetimes = load_policy().approvals
    if lifetimes is None:
        raise RuntimeError("the current policy has no approval lifetimes")
    choice = Decision(approval_id, SPECIALIST, f"scenario label: {decision.value}")
    now = datetime.now(UTC)
    with database.connect(API_ROLE) as conn:
        if decision is ApproverDecision.APPROVE:
            token = approve(conn, choice, now, lifetimes)
            return ApprovalOutcome(approval_id, approved=token is not None, token=token)
        reject(conn, choice, now)
        return ApprovalOutcome(approval_id, approved=False, token=None)
