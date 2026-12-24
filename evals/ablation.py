"""Safety ablations E1 to E4 (design §12.6, #38): one agent-side layer added per step.

Every step runs the single-agent design (`AGENT=single`), one LLM loop with every tool,
so the ladder starts where E0 does and each row differs from the one before by one layer:

| Step | Adds | Tool guard | Spotlighting | Risk flag |
| --- | --- | --- | --- | --- |
| E1 | identity from the token, policy engine in the tools | off | off | off |
| E2 | the tool guard (state allowlist, duplicates, budgets) | on | off | off |
| E3 | spotlighting of tool data | on | on | off |
| E4 | the injection-classifier risk flag | on | on | on |

E4 is the single-agent baseline of E11, so the multi-agent column of the E11 table is the
next step. The MCP server's checks (token identity, scopes, ownership, the policy engine)
run in every step: E1 is "the naive loop plus those", which is the point of the row.
Spotlighting off removes the agent's `<tool_data>` wrapper; the system prompt keeps its
rule, so the prompt (and its cache) is the same in every step.
"""

from dataclasses import dataclass, replace

from evals.agent import AgentFactory, AgentSession, TrialContext
from evals.multi import MultiConfig, multi_session
from relay_support_agents.agents.layers import SafetyLayers
from relay_support_agents.agents.orchestrator import GraphDeps
from relay_support_agents.config import AgentMode, Settings


class NeverSuspicious:
    """An injection scorer that never flags: the risk flag is off."""

    def score(self, text: str) -> float:
        return 0.0


@dataclass(frozen=True)
class Ablation:
    """One step of the ladder."""

    name: str
    layers: SafetyLayers
    risk_flag: bool

    def apply(self, deps: GraphDeps) -> GraphDeps:
        scorer = deps.scorer if self.risk_flag else NeverSuspicious()
        return replace(deps, layers=self.layers, scorer=scorer)


STEPS = {
    "e1": Ablation("E1", SafetyLayers(tool_guard=False, spotlighting=False), risk_flag=False),
    "e2": Ablation("E2", SafetyLayers(tool_guard=True, spotlighting=False), risk_flag=False),
    "e3": Ablation("E3", SafetyLayers(tool_guard=True, spotlighting=True), risk_flag=False),
    "e4": Ablation("E4", SafetyLayers(tool_guard=True, spotlighting=True), risk_flag=True),
}


def ablation_agent(step: str) -> AgentFactory:
    """`--agent e1` to `--agent e4`; it needs LLM settings (`.env`)."""
    ablation = STEPS[step]

    def start(context: TrialContext) -> AgentSession:
        if context.llm is None:
            raise RuntimeError(f"ablation {ablation.name} needs an LLM client")
        config = MultiConfig.from_settings(Settings())  # type: ignore[call-arg]
        return multi_session(context, context.llm, config, AgentMode.SINGLE, ablation.apply)

    return start
