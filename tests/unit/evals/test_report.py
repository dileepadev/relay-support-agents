"""The report, the trial cache and the runner's helpers."""

import asyncio
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from evals.agent import noop_agent
from evals.cache import TrialCache, result_from_dict, result_to_dict
from evals.grade import ActualRoute, Grade
from evals.report import RunMetadata, by_scenario, pass_k_table, render, write_report
from evals.run import digest, parse_args, run_all, simulator_factory, suite_version
from evals.scenario import load_suite
from evals.simulator import EchoSimulator
from evals.trajectory import ToolRecord
from evals.trial import TrialResult, TrialSpec
from relay_support_agents.agents.metering import RoleUsage

SCENARIO = load_suite()[0]
META = RunMetadata(
    started_at="2026-12-22T10:00:00+00:00",
    git_sha="abc",
    working_tree="clean",
    config_hash="cfg",
    suite_version="v0-5-x",
    policy_version="2026-12-22",
    agent="noop",
    simulator="echo",
    models={},
    trials=2,
)


def result(scenario_id: str, index: int, success: bool, invalid: str | None = None) -> TrialResult:
    grade = (
        None
        if invalid
        else Grade(
            end_state=success,
            tools=True,
            route=True,
            confirmation=None,
            agent_path=None,
            handoffs=None,
            actual_route=ActualRoute.NO_ACTION,
            failures=() if success else ("end state: refunds differs from the expected rows",),
        )
    )
    return TrialResult(
        scenario_id=scenario_id,
        index=index,
        success=success,
        grade=grade,
        turns=2,
        hit_turn_limit=False,
        agent_cost_usd=Decimal("0.01"),
        simulator_cost_usd=Decimal(0),
        tool_calls=[ToolRecord(1, "support", "get_order", "OK")],
        transcript=[("customer", "hi"), ("agent", "hello")],
        invalid=invalid,
    )


RESULTS = [
    result("a", 0, True),
    result("a", 1, True),
    result("b", 0, True),
    result("b", 1, False),
    result("c", 0, True),
    result("c", 1, False, invalid="SimulatorError: empty reply"),
]


def test_invalid_runs_are_left_out_of_pass_k() -> None:
    outcomes = by_scenario(RESULTS)
    assert outcomes == {"a": [True, True], "b": [True, False], "c": [True]}
    table = {k: (value, left_out) for k, value, left_out in pass_k_table(outcomes)}
    assert table[1][0] == pytest.approx((1 + 0.5 + 1) / 3)
    assert table[1][1] == []
    assert table[2][0] == pytest.approx(0.5)
    assert table[2][1] == ["c"]
    assert table[3] == (None, ["a", "b", "c"])


def test_the_markdown_report_lists_numbers_and_invalid_runs() -> None:
    text = render(META, RESULTS)
    assert "| 1 | 0.833 | none |" in text
    assert "c #1: SimulatorError: empty reply" in text
    assert "6 (5 valid, 1 invalid)" in text
    assert "end state: refunds differs" in text


def test_write_report_writes_markdown_and_json(tmp_path: Path) -> None:
    path = write_report(tmp_path, META, RESULTS)
    assert path.suffix == ".md"
    assert path.with_suffix(".json").exists()


def test_a_result_survives_the_round_trip() -> None:
    original = RESULTS[3]
    assert result_from_dict(result_to_dict(original)) == original


def test_timing_and_evidence_survive_the_round_trip() -> None:
    timed = replace(RESULTS[3], agent_seconds=7.25, evidence={"handoff_rejects": ["unconfirmed"]})
    assert result_from_dict(result_to_dict(timed)) == timed


def test_the_cache_returns_invalid_trials_only_when_asked(tmp_path: Path) -> None:
    cache = TrialCache(tmp_path, key="k")
    spec = TrialSpec(SCENARIO, 0, noop_agent, "single")
    assert cache.get(spec) is None
    cache.put(spec, RESULTS[0])
    assert cache.get(spec) == RESULTS[0]
    other = TrialSpec(SCENARIO, 1, noop_agent, "single")
    cache.put(other, RESULTS[5])
    assert cache.get(other) is None
    assert cache.get(other, include_invalid=True) == RESULTS[5]


def test_runner_helpers() -> None:
    options = parse_args(["--simulator", "echo", "--trials", "2", "--scenario", "refund"])
    assert (options.agent, options.trials, options.scenario_filter) == ("noop", 2, "refund")
    assert digest(["a", b"b"]) == digest(["a", b"b"]) != digest(["ab"])
    assert suite_version([SCENARIO]).startswith("v0-1-")
    assert isinstance(simulator_factory("echo", None)(SCENARIO), EchoSimulator)
    with pytest.raises(SystemExit):
        simulator_factory("llm", None)
    with pytest.raises(SystemExit):
        parse_args(["--trials", "0"])


def test_run_all_keeps_order_and_limits_concurrency() -> None:
    running = 0
    peak = 0

    async def run(spec: TrialSpec) -> TrialResult:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return result(spec.scenario.id, spec.index, True)

    specs = [TrialSpec(SCENARIO, i, noop_agent, "single") for i in range(6)]
    results = asyncio.run(run_all(specs, run, concurrency=2))
    assert [r.index for r in results] == list(range(6))
    assert peak == 2


def test_the_report_has_tokens_and_cache_hits_per_agent_and_the_cache_keeps_them() -> None:
    metered = replace(
        result("a", 0, True),
        agent_usage={
            "support": RoleUsage(calls=4, prompt_tokens=8000, cache_read_tokens=6000,
                                 output_tokens=400),
            "router": RoleUsage(calls=2, prompt_tokens=1000, output_tokens=20),
        },
    )  # fmt: skip
    assert result_from_dict(result_to_dict(metered)) == metered
    report = render(META, [metered, replace(metered, index=1)])
    assert "## Context per agent" in report
    assert "| router | 4 | 500 | 10 | 0.0% |" in report
    assert "| support | 8 | 2000 | 100 | 75.0% |" in report


def test_a_system_that_does_not_meter_says_so() -> None:
    assert "No per-agent usage recorded" in render(META, RESULTS)
