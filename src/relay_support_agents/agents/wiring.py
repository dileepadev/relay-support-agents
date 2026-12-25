"""Builds the graph's dependencies from settings; shared by the agent API and the evals.

Writes that belong to the API's database role (handoff records, risk flags) go through a
connection factory, so the API passes its pool and the evals pass a trial's schema.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal

import psycopg

from relay_support_agents.agents.actions import ActionsLlmAgent
from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.contracts import RiskFlag
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.guards.input import InputLimits, PatternScorer
from relay_support_agents.agents.handoff import HandoffRecord, record_handoff
from relay_support_agents.agents.notices import operator_notices
from relay_support_agents.agents.orchestrator import GraphDeps
from relay_support_agents.agents.ports import Agents, ChatModel, ToolPort
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.config import AgentMode, Settings
from relay_support_agents.domain.conversations import add_risk_flag
from relay_support_agents.domain.switches import add_spend
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.services.tickets import EscalationReason

Connect = Callable[[], AbstractContextManager[psycopg.Connection]]


@dataclass(frozen=True)
class GraphConfig:
    """The settings the graph needs, so tests can build them without an `.env`."""

    budgets: Budgets
    input_limits: InputLimits
    chat_rate_limit: int
    store_domains: tuple[str, ...]
    max_reply_chars: int
    window: HistoryWindow
    operator_notices: tuple[str, ...] = ()
    agents_off: EscalationReason | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> "GraphConfig":
        return cls(
            Budgets.from_settings(settings),
            InputLimits(settings.max_message_chars, settings.injection_score_threshold),
            settings.chat_rate_limit_per_minute,
            settings.store_link_domains,
            settings.max_reply_chars,
            HistoryWindow(settings.context_compact_turns, settings.context_compact_tokens),
            operator_notices(settings.write_tools_enabled),
        )

    def with_switches(
        self, agent_enabled: bool, write_tools_enabled: bool, agents_off: EscalationReason | None
    ) -> "GraphConfig":
        """The database switches on top of the settings: off in either place means off.

        `agents_off` is the reason the switches give (kill switch or daily cap); agents
        turned off in the settings stop with the reason `other`."""
        tools = self.budgets.tools
        agents = tools.agent_enabled and agent_enabled
        writes = tools.write_tools_enabled and write_tools_enabled
        limits = replace(tools, agent_enabled=agents, write_tools_enabled=writes)
        if agents_off is None and not agents:
            agents_off = EscalationReason.OTHER
        return replace(
            self,
            budgets=replace(self.budgets, tools=limits),
            operator_notices=operator_notices(writes),
            agents_off=agents_off,
        )


def now() -> datetime:
    return datetime.now(UTC)


def handoff_writer(connect: Connect) -> Callable[[HandoffRecord], None]:
    def write(record: HandoffRecord) -> None:
        with connect() as conn:
            record_handoff(conn, record, now=now())

    return write


def spend_writer(connect: Connect) -> Callable[[str, Decimal], None]:
    def write(conversation_id: str, cost: Decimal) -> None:
        with connect() as conn:
            add_spend(conn, conversation_id, cost, now())

    return write


def flag_writer(connect: Connect) -> Callable[[str, RiskFlag], None]:
    def write(conversation_id: str, flag: RiskFlag) -> None:
        with connect() as conn:
            add_risk_flag(conn, conversation_id, flag)

    return write


def multi_agents(model: ChatModel) -> Agents:
    return Agents(SupportLlmAgent(model), EscalationLlmAgent(model), ActionsLlmAgent(model))


@dataclass(frozen=True)
class Team:
    """The chat model and the agents that use it.

    The app only builds `Team.multi`; the eval-only single agent is put together in `evals/`.
    """

    model: ChatModel
    agents: Agents

    @classmethod
    def multi(cls, model: ChatModel) -> "Team":
        return cls(model, multi_agents(model))


@dataclass(frozen=True)
class Who:
    """The conversation the graph runs for (from the authenticated session) and the design."""

    conversation_id: str
    customer_id: str
    mode: AgentMode = AgentMode.MULTI


def graph_deps(
    who: Who,
    team: Team,
    port: ToolPort,
    config: GraphConfig,
    connect: Connect,
) -> GraphDeps:
    """The graph's dependencies for one conversation."""
    return GraphDeps(
        conversation_id=who.conversation_id,
        customer_id=who.customer_id,
        model=team.model,
        port=port,
        agents=team.agents,
        budgets=config.budgets,
        input_limits=config.input_limits,
        limiter=RateLimiter(limit=config.chat_rate_limit),
        scorer=PatternScorer(),
        store_domains=config.store_domains,
        window=config.window,
        operator_notices=config.operator_notices,
        agents_off=config.agents_off,
        record_spend=spend_writer(connect),
        max_reply_chars=config.max_reply_chars,
        record_handoff=handoff_writer(connect),
        flag_conversation=flag_writer(connect),
        clock=now,
        agent_mode=who.mode.value,
    )
