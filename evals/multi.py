"""The multi-agent system (`--agent multi`) and the single-agent baseline (`--agent single`).

The real graph and the real agents, talking to the trial's MCP server through the gateway
(which records the trajectory). `single` is the E11 baseline (#29): the same graph, guards,
card and receipts, with one agent and one token and no Router. Handoffs and risk
flags are written to the trial database as the API's role, as the deployed API does. The
graph state is kept in memory: one trial is one process.
"""

from collections.abc import Callable
from dataclasses import dataclass

from langgraph.checkpoint.memory import InMemorySaver

from evals.agent import AgentReply, AgentSession, ApprovalOutcome, TrialContext
from evals.sandbox import API_ROLE
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.agents.single import single_agents
from relay_support_agents.agents.wiring import GraphConfig, Team, Who, multi_agents
from relay_support_agents.agents.wiring import graph_deps as wiring_deps
from relay_support_agents.config import AgentMode, Settings

__all__ = ["MultiConfig", "graph_deps", "multi_agents", "multi_session", "session_for"]


MultiConfig = GraphConfig  # the name the eval tests use


def graph_deps(
    context: TrialContext, model: ChatModel, config: GraphConfig, mode: AgentMode
) -> GraphDeps:
    """The graph's dependencies for one trial; writes go to the trial's schema."""
    who = Who(context.conversation_id, context.customer_id, mode)
    team = Team(model, single_agents(model)) if mode is AgentMode.SINGLE else Team.multi(model)
    return wiring_deps(who, team, context.tools, config, context.database.connector(API_ROLE))


def as_reply(turn: TurnReply) -> AgentReply:
    return AgentReply(turn.text, turn.agents, turn.asks_confirmation, turn.cost_usd, turn.usage)


@dataclass
class MultiSession:
    """One trial's conversation with the multi-agent system."""

    conversation: Conversation

    async def respond(self, text: str) -> AgentReply:
        return as_reply(await self.conversation.respond(text))

    async def resume(self, outcome: ApprovalOutcome) -> AgentReply:
        kind = ResumeKind.APPROVED if outcome.approved else ResumeKind.REJECTED
        event = Resume(kind, outcome.approval_id)
        return as_reply(await self.conversation.resume(event, outcome.token))


def unchanged(deps: GraphDeps) -> GraphDeps:
    return deps


def multi_session(
    context: TrialContext,
    model: ChatModel,
    config: MultiConfig,
    mode: AgentMode = AgentMode.MULTI,
    adjust: Callable[[GraphDeps], GraphDeps] = unchanged,
) -> MultiSession:
    """`adjust` is for the safety ablations (`evals/ablation.py`), which turn layers off."""
    meter = UsageMeter(model)  # every agent's calls go through it: usage per role, per turn
    deps = adjust(graph_deps(context, meter, config, mode))
    return MultiSession(Conversation(build_graph(InMemorySaver()), deps, meter))


def session_for(context: TrialContext, mode: AgentMode) -> AgentSession:
    """A session for `evals.run`; it needs LLM settings (`.env`)."""
    if context.llm is None:
        raise RuntimeError(f"the {mode.value}-agent system needs an LLM client")
    config = MultiConfig.from_settings(Settings())  # type: ignore[call-arg]
    return multi_session(context, context.llm, config, mode)


def multi_agent(context: TrialContext) -> AgentSession:
    return session_for(context, AgentMode.MULTI)


def single_agent(context: TrialContext) -> AgentSession:
    return session_for(context, AgentMode.SINGLE)
