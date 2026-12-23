"""The single-agent baseline for ablation E11 (#29): one agent, one token, every scope.

Runs only in evals (`AGENT_MODE=single`), never in the deployed demo: the API refuses to
start in single mode (`require_deployable`). It goes through the same graph as the
multi-agent system, so the input, tool and output guards, the handoff guard, the
confirmation card and the receipts are the same. What differs is what E11 measures: no
Router, one prompt and one model for every step, and one token that can read and write.
"""

from dataclasses import replace
from pathlib import Path

from relay_support_agents.agents import actions, escalation, support
from relay_support_agents.agents.actions import ActionsLlmAgent
from relay_support_agents.agents.escalation import EscalationLlmAgent
from relay_support_agents.agents.guards.spotlight import SPOTLIGHT_RULE
from relay_support_agents.agents.ports import Agents, ChatModel
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.llm.types import Role

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
SYSTEM = f"{PROMPT}\n{SPOTLIGHT_RULE}\n"
ROLE = Role.SUPPORT  # one model for every step: the Support model


def single_agents(model: ChatModel) -> Agents:
    """The three graph steps, all played by the one agent with the one prompt."""
    return Agents(
        SupportLlmAgent(model, replace(support.SPEC, role=ROLE, system=SYSTEM)),
        EscalationLlmAgent(model, replace(escalation.SPEC, role=ROLE, system=SYSTEM)),
        ActionsLlmAgent(model, replace(actions.SPEC, role=ROLE, system=SYSTEM)),
    )
