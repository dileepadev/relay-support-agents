"""Ablations E5 to E10 and E12 (design §12.6, #58, #59): one change to the multi-agent design each.

Every variant runs the multi-agent design (`AGENT=multi`) with one thing changed, so it is
compared with `multi` from the same run:

| Variant | What changes |
| --- | --- |
| `e5-plain` | a plain Python loop runs the same nodes instead of LangGraph (`plain_loop.py`) |
| `e6-router-small` | the Router on a smaller model |
| `e6-llama` | every agent on a model from another family |
| `e7-no-cache` | a unique first line in every agent's system prompt, so no prefix is reused |
| `e8-think-off`, `e8-think-on` | a hybrid model with thinking off, then on (same output room) |
| `e9-sim-llama` | the user simulator from another model family |
| `e10-policy-prompt` | every help article in Support's prompt, and no compaction |
| `e12-code-actions` | the Actions step as code (`agents/actions/executor.py`) |

The models a variant uses come from `config/ablations.yaml`. E10 puts the policy *wording*
in the prompt for the comparison only; the policy engine still decides every action. None
of this is reachable from the app: only the eval runners build a variant.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import yaml
from langgraph.checkpoint.memory import InMemorySaver

from evals.agent import AgentFactory, AgentSession, TrialContext
from evals.multi import MultiConfig, MultiSession, graph_deps, unchanged
from evals.plain_loop import PlainLoop
from relay_support_agents.agents.actions.executor import ActionsCodeExecutor
from relay_support_agents.agents.conversation import Conversation
from relay_support_agents.agents.metering import UsageMeter
from relay_support_agents.agents.orchestrator import GraphDeps, build_graph
from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.agents.support import SPEC as SUPPORT_SPEC
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.config import AgentMode, Settings
from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.types import LlmRequest, LlmResponse, Role

ABLATIONS_FILE = Path(__file__).resolve().parent.parent / "config" / "ablations.yaml"
NO_COMPACTION = HistoryWindow(compact_turns=10**6, compact_tokens=10**9)
THINKING_TOKENS = 4096  # E8: room for a hybrid model's thinking on top of each agent's output limit


@dataclass(frozen=True)
class NoPrefixCache:
    """Starts every system prompt with a new line, so no provider can reuse a cached prefix."""

    inner: ChatModel

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        system = f"Request {uuid4().hex}.\n{request.system}"
        return self.inner.complete(role, request.model_copy(update={"system": system}))


@dataclass(frozen=True)
class ThinkingHeadroom:
    """Adds output room for thinking, which counts against each agent's output limit."""

    inner: ChatModel
    extra_tokens: int = THINKING_TOKENS

    def complete(self, role: Role, request: LlmRequest) -> LlmResponse:
        room = request.max_tokens + self.extra_tokens
        return self.inner.complete(role, request.model_copy(update={"max_tokens": room}))


def help_articles() -> str:
    """Every help article, filled from the current policy, as the help center serves them."""
    rows = help_article_rows(load_policy(), datetime.now(UTC))
    return "\n\n".join(f"{row['title']}\n{row['body']}" for row in rows)


def policy_in_prompt(deps: GraphDeps) -> GraphDeps:
    """E10: the help center in Support's system prompt, and the full history in every view."""
    system = f"{SUPPORT_SPEC.system}\nThe store's help articles, in full:\n\n{help_articles()}\n"
    support = SupportLlmAgent(deps.model, replace(SUPPORT_SPEC, system=system))
    return replace(deps, agents=replace(deps.agents, support=support), window=NO_COMPACTION)


def code_actions(deps: GraphDeps) -> GraphDeps:
    """E12: the confirmed request goes to the write tool without a model."""
    return replace(deps, agents=replace(deps.agents, actions=ActionsCodeExecutor()))


def same_model(model: ChatModel) -> ChatModel:
    return model


# What runs the turns: LangGraph's compiled graph, or E5's plain loop (`plain_loop.py`).
GraphFactory = Callable[[], Any]


def compiled_graph() -> Any:
    return build_graph(InMemorySaver())


def plain_loop() -> Any:
    return PlainLoop()


@dataclass(frozen=True)
class Variant:
    """One ablation: how the graph's deps, the agents' model and the runner change."""

    ablation: str
    adjust: Callable[[GraphDeps], GraphDeps] = unchanged
    wrap: Callable[[ChatModel], ChatModel] = same_model
    graph: GraphFactory = compiled_graph


VARIANTS = {
    "e5-plain": Variant("E5", graph=plain_loop),
    "e6-router-small": Variant("E6"),
    "e6-llama": Variant("E6"),
    "e7-no-cache": Variant("E7", wrap=NoPrefixCache),
    "e8-think-off": Variant("E8", wrap=ThinkingHeadroom),
    "e8-think-on": Variant("E8", wrap=ThinkingHeadroom),
    "e9-sim-llama": Variant("E9"),
    "e10-policy-prompt": Variant("E10", adjust=policy_in_prompt),
    "e12-code-actions": Variant("E12", adjust=code_actions),
}


def overrides(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """The settings each variant changes, by variant name (`config/ablations.yaml`)."""
    text = (path or ABLATIONS_FILE).read_text(encoding="utf-8")
    loaded = yaml.safe_load(text) or {}
    return cast(dict[str, dict[str, Any]], loaded)


def settings_for(agent: str, settings: Settings) -> Settings:
    """The run's settings with the variant's changes; other agents get them unchanged."""
    changes = overrides().get(agent, {})
    unknown = set(changes) - set(Settings.model_fields)
    if unknown:
        raise ValueError(f"{ABLATIONS_FILE.name}: {agent} sets unknown settings {sorted(unknown)}")
    return settings.model_copy(update=changes)


def variant_agent(name: str) -> AgentFactory:
    """`--agent e5-plain` and the rest; they need LLM settings (`.env`)."""
    variant = VARIANTS[name]

    def start(context: TrialContext) -> AgentSession:
        if context.llm is None:
            raise RuntimeError(f"ablation {variant.ablation} needs an LLM client")
        config = MultiConfig.from_settings(Settings())  # type: ignore[call-arg]
        meter = UsageMeter(variant.wrap(context.llm))  # as in `multi_session`: usage per role
        deps = variant.adjust(graph_deps(context, meter, config, AgentMode.MULTI))
        return MultiSession(Conversation(variant.graph(), deps, meter))

    return start
