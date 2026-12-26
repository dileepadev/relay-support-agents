"""The ablations E5 to E10 and E12 (#58, #59): one change each, registered in both runners."""

from pathlib import Path

import pytest
import yaml

from evals.plain_loop import PlainLoop
from evals.redteam.run import parse_args as redteam_args
from evals.run import AGENTS
from evals.run import parse_args as run_args
from evals.variants import (
    NO_COMPACTION,
    THINKING_TOKENS,
    VARIANTS,
    NoPrefixCache,
    ThinkingHeadroom,
    code_actions,
    help_articles,
    overrides,
    policy_in_prompt,
    settings_for,
)
from relay_support_agents.agents.actions.executor import ActionsCodeExecutor
from relay_support_agents.agents.support import SPEC as SUPPORT_SPEC
from relay_support_agents.agents.support import SupportLlmAgent
from relay_support_agents.config import Settings
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.llm.pricing import load_price_table
from relay_support_agents.llm.types import LlmRequest, Role, UserText
from tests.unit.agents.scripted import ScriptedModel, StubSupport, agents, answer, make_deps
from tests.unit.llm.test_factory import settings_with

ROOT = Path(__file__).resolve().parents[3]
MODEL_FIELDS = ("router_model", "support_model", "actions_model", "escalation_model",
                "simulator_model")  # fmt: skip


def test_every_variant_runs_the_multi_agent_design_in_both_runners() -> None:
    for name in VARIANTS:
        assert AGENTS[name][1] == "multi"
        assert run_args(["--agent", name]).agent == name
        assert redteam_args(["--agent", name]).agent == name


def test_the_variants_only_change_known_settings_with_free_local_models() -> None:
    prices = load_price_table(ROOT / "config" / "pricing.yaml")
    for name, changes in overrides().items():
        assert name in VARIANTS
        assert set(changes) <= set(Settings.model_fields)
        for field in MODEL_FIELDS:
            if field in changes:
                price = prices.get(changes[field])
                assert price.provider.value == "ollama", (name, field)
                assert price.input == price.output == 0


def test_settings_for_applies_a_variants_models_and_leaves_others_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = settings_with(monkeypatch)
    small = settings_for("e6-router-small", settings)
    assert small.router_model == "qwen3:1.7b"
    assert small.support_model == settings.support_model
    assert settings_for("multi", settings) == settings
    thinking = settings_for("e8-think-on", settings)
    assert thinking.ollama_reasoning == {"qwen3:4b": "medium"}
    assert settings_for("e8-think-off", settings).ollama_reasoning == {"qwen3:4b": "none"}


def test_settings_for_refuses_an_unknown_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bad = tmp_path / "ablations.yaml"
    bad.write_text(yaml.safe_dump({"e6-llama": {"router_modle": "llama3.2:3b"}}))
    monkeypatch.setattr("evals.variants.ABLATIONS_FILE", bad)
    with pytest.raises(ValueError, match="router_modle"):
        settings_for("e6-llama", settings_with(monkeypatch))


def test_a_variant_with_local_models_builds_a_client(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_for("e9-sim-llama", settings_with(monkeypatch, SIMULATOR_MODEL="x"))
    assert settings.simulator_model == "llama3.2:3b"
    assert build_llm_client(settings) is not None


def test_no_prefix_cache_makes_each_system_prompt_start_differently() -> None:
    model = ScriptedModel({Role.SUPPORT: [answer(Role.SUPPORT), answer(Role.SUPPORT)]})
    wrapped = NoPrefixCache(model)
    request = LlmRequest(system="You help.", messages=(UserText(text="hi"),), max_tokens=10)
    wrapped.complete(Role.SUPPORT, request)
    wrapped.complete(Role.SUPPORT, request)
    (_, first), (_, second) = model.requests
    assert first.system != second.system
    assert first.system.endswith("\nYou help.")
    assert second.system.endswith("\nYou help.")
    assert first.messages == request.messages


def test_thinking_headroom_adds_output_room_and_keeps_the_request() -> None:
    model = ScriptedModel({Role.ROUTER: [answer(Role.ROUTER)]})
    request = LlmRequest(system="You route.", messages=(UserText(text="hi"),), max_tokens=400)
    ThinkingHeadroom(model).complete(Role.ROUTER, request)
    ((_, sent),) = model.requests
    assert sent.max_tokens == 400 + THINKING_TOKENS
    assert sent.model_copy(update={"max_tokens": 400}) == request


def test_both_e8_variants_get_the_same_thinking_room() -> None:
    assert VARIANTS["e8-think-off"].wrap is VARIANTS["e8-think-on"].wrap is ThinkingHeadroom


def test_policy_in_prompt_gives_support_every_article_and_no_compaction() -> None:
    model = ScriptedModel({})
    deps = policy_in_prompt(make_deps(model, agents(StubSupport([]))))
    support = deps.agents.support
    assert isinstance(support, SupportLlmAgent)
    system = vars(support)["_spec"].system
    assert system.startswith(SUPPORT_SPEC.system)
    assert help_articles() in system
    assert deps.window == NO_COMPACTION
    assert deps.agents.actions is not None


def test_code_actions_replaces_only_the_actions_agent() -> None:
    before = make_deps(ScriptedModel({}), agents(StubSupport([])))
    after = code_actions(before)
    assert isinstance(after.agents.actions, ActionsCodeExecutor)
    assert after.agents.support is before.agents.support
    assert after.agents.escalation is before.agents.escalation


def test_only_e5_swaps_the_graph() -> None:
    plain = [name for name, variant in VARIANTS.items() if isinstance(variant.graph(), PlainLoop)]
    assert plain == ["e5-plain"]
