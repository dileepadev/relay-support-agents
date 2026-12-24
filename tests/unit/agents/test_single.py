"""The single-agent baseline (#29): same graph and guards, one agent, one token, eval-only."""

import ast
from dataclasses import replace
from pathlib import Path

import anyio
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_support_agents.agents.conversation import Conversation
from relay_support_agents.agents.orchestrator import build_graph
from relay_support_agents.agents.ports import SupportOutcome
from relay_support_agents.agents.single import SYSTEM, single_agents
from relay_support_agents.agents.tool_access import AGENT_TOOLS
from relay_support_agents.config import AgentMode, NotDeployableError, require_deployable
from relay_support_agents.llm.types import Role
from relay_support_agents.mcp_server.auth import AgentName
from tests.unit.agents.scripted import (
    REQUEST,
    FakePort,
    ScriptedModel,
    StubSupport,
    agents,
    answer,
    make_deps,
)

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src" / "relay_support_agents"


class FakeSettings:
    def __init__(self, mode: AgentMode) -> None:
        self.agent_mode = mode


def test_the_deployed_app_refuses_single_mode() -> None:
    with pytest.raises(NotDeployableError, match="eval-only"):
        require_deployable(FakeSettings(AgentMode.SINGLE))  # type: ignore[arg-type]
    require_deployable(FakeSettings(AgentMode.MULTI))  # type: ignore[arg-type]


def test_the_deployment_template_selects_multi() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    [mode] = [line for line in lines if line.startswith("AGENT_MODE=")]
    assert mode.split("#")[0].strip() == "AGENT_MODE=multi"


def test_no_app_module_builds_the_single_agent() -> None:
    importers = []
    for path in SRC.rglob("*.py"):
        if "single" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("agents.single"):
                importers.append(path.relative_to(SRC))
    assert importers == []  # only evals import it


def test_single_mode_skips_the_router_and_uses_the_one_token() -> None:
    port = FakePort()
    support = StubSupport([SupportOutcome(reply="It was delivered.")])
    model = ScriptedModel({})  # a Router call would fail: there is no Router script
    deps = replace(make_deps(model, agents(support), port), agent_mode="single")
    chat = Conversation(build_graph(InMemorySaver()), deps)
    turn = anyio.run(chat.respond, "Where is HP-10101?")
    assert turn.text == "It was delivered."
    assert turn.agents == ()  # one agent: the harness grades no agent path
    assert {agent for agent, _, _ in port.calls} == {AgentName.SINGLE}


def test_the_single_agent_uses_one_prompt_and_one_model_for_every_step() -> None:
    model = ScriptedModel(
        {
            Role.SUPPORT: [
                answer(
                    Role.SUPPORT, kind="action", reply=None, escalate=None, request=dict(REQUEST)
                )
            ]
        }
    )
    trio = single_agents(model)
    specs = [trio.support._spec, trio.escalation._spec, trio.actions._spec]  # type: ignore[attr-defined]
    assert {spec.role for spec in specs} == {Role.SUPPORT}
    assert {spec.system for spec in specs} == {SYSTEM}
    assert "escalate_to_human" in AGENT_TOOLS[AgentName.SINGLE]
