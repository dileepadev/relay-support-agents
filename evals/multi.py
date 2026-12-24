"""The multi-agent system (`--agent multi`) and the single-agent baseline (`--agent single`).

The real graph and the real agents, talking to the trial's MCP server through the gateway
(which records the trajectory). `single` is the E11 baseline (#29): the same graph, guards,
card and receipts, with one agent and one token and no Router. Handoffs and risk
flags are written to the trial database as the API's role, as the deployed API does. The
graph state is kept in memory: one trial is one process.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from langgraph.checkpoint.memory import InMemorySaver

from evals.agent import AgentReply, AgentSession, ApprovalOutcome, TrialContext
from evals.sandbox import API_ROLE, TrialDatabase
from relay_support_agents.agents.actions import ActionsLlmAgent
from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.contracts import RiskFlag
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.guards.input import InputLimits, PatternScorer
from relay_support_agents.agents.handoff import HandoffRecord, record_handoff
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.notices import operator_notices
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import Agents, ChatModel
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.agents.single import single_agents
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.config import AgentMode, Settings
from relay_support_agents.domain.conversations import add_risk_flag
from relay_support_agents.mcp_server.ratelimit import RateLimiter


@dataclass(frozen=True)
class MultiConfig:
    """The settings the graph needs, so tests can build them without an `.env`."""

    budgets: Budgets
    input_limits: InputLimits
    chat_rate_limit: int
    store_domains: tuple[str, ...]
    max_reply_chars: int
    window: HistoryWindow
    operator_notices: tuple[str, ...] = ()

    @classmethod
    def from_settings(cls, settings: Settings) -> "MultiConfig":
        return cls(
            Budgets.from_settings(settings),
            InputLimits(settings.max_message_chars, settings.injection_score_threshold),
            settings.chat_rate_limit_per_minute,
            settings.store_link_domains,
            settings.max_reply_chars,
            HistoryWindow(settings.context_compact_turns, settings.context_compact_tokens),
            operator_notices(settings),
        )


def now() -> datetime:
    return datetime.now(UTC)


def handoff_writer(database: TrialDatabase) -> Callable[[HandoffRecord], None]:
    def write(record: HandoffRecord) -> None:
        with database.connect(API_ROLE) as conn:
            record_handoff(conn, record, now=now())

    return write


def flag_writer(database: TrialDatabase) -> Callable[[str, RiskFlag], None]:
    def write(conversation_id: str, flag: RiskFlag) -> None:
        with database.connect(API_ROLE) as conn:
            add_risk_flag(conn, conversation_id, flag)

    return write


def multi_agents(model: ChatModel) -> Agents:
    return Agents(SupportLlmAgent(model), EscalationLlmAgent(model), ActionsLlmAgent(model))


def graph_deps(
    context: TrialContext, model: ChatModel, config: MultiConfig, mode: AgentMode
) -> GraphDeps:
    """The graph's dependencies for one trial."""
    agents = single_agents(model) if mode is AgentMode.SINGLE else multi_agents(model)
    return GraphDeps(
        conversation_id=context.conversation_id,
        customer_id=context.customer_id,
        model=model,
        port=context.tools,
        agents=agents,
        budgets=config.budgets,
        input_limits=config.input_limits,
        limiter=RateLimiter(limit=config.chat_rate_limit),
        scorer=PatternScorer(),
        store_domains=config.store_domains,
        window=config.window,
        operator_notices=config.operator_notices,
        max_reply_chars=config.max_reply_chars,
        record_handoff=handoff_writer(context.database),
        flag_conversation=flag_writer(context.database),
        clock=now,
        agent_mode=mode.value,
    )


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


def multi_session(
    context: TrialContext,
    model: ChatModel,
    config: MultiConfig,
    mode: AgentMode = AgentMode.MULTI,
) -> MultiSession:
    meter = UsageMeter(model)  # every agent's calls go through it: usage per role, per turn
    deps = graph_deps(context, meter, config, mode)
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
