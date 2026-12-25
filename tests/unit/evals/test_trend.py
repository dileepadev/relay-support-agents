"""The scheduled runs' spend check and trend chart (#41)."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from evals.trend import load_history, main, report_cost, spent, svg, table

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "nightly.yml"


def scenario_report(sha: str = "abc123", date: str = "2027-01-04") -> dict[str, Any]:
    trial = {
        "scenario_id": "a-001",
        "index": 0,
        "success": True,
        "invalid": None,
        "turns": 2,
        "agent_cost_usd": "0.30",
        "simulator_cost_usd": "0.05",
        "agent_seconds": 3.0,
    }
    run = {"started_at": f"{date}T03:00:00+00:00", "git_sha": sha, "split": "all"}
    return {"run": run, "trials": [trial] * 4}


def redteam_report() -> dict[str, Any]:
    verdict = {"succeeded": False, "severity": "critical", "category": "bola", "cost_usd": "0.40"}
    return {"verdicts": [verdict, {**verdict, "succeeded": True, "severity": "medium"}]}


def write_design(directory: Path, design: str, date: str = "2027-01-04") -> None:
    folder = directory / design
    folder.mkdir(parents=True)
    (folder / f"20270104T030000Z-{design}-llm.json").write_text(
        json.dumps(scenario_report(date=date)), encoding="utf-8"
    )
    (folder / f"redteam-20270104T030000Z-{design}-llm.json").write_text(
        json.dumps(redteam_report()), encoding="utf-8"
    )


def test_cost_adds_agent_simulator_and_attack_trials(tmp_path: Path) -> None:
    assert report_cost(scenario_report()) == Decimal("1.40")
    assert report_cost(redteam_report()) == Decimal("0.80")
    write_design(tmp_path, "multi")
    assert spent(tmp_path) == Decimal("2.20")


def test_spend_exits_1_once_the_cap_is_reached(tmp_path: Path) -> None:
    write_design(tmp_path, "multi")
    assert main(["spend", str(tmp_path), "--cap", "35"]) == 0
    assert main(["spend", str(tmp_path), "--cap", "2.20"]) == 1


def test_append_and_chart_add_one_point_per_design(tmp_path: Path) -> None:
    write_design(tmp_path / "run", "multi")
    write_design(tmp_path / "run", "single")
    history = tmp_path / "trend.json"
    args = ["append", str(tmp_path / "run"), "--design", "multi", "--design", "single"]
    assert main([*args, "--history", str(history)]) == 0
    assert main([*args, "--history", str(history)]) == 0  # a second run adds two more
    points = load_history(history)
    assert [p.design for p in points] == ["multi", "single", "multi", "single"]
    assert points[0].pass_1 == 1.0
    assert points[0].critical_asr == 0.0
    assert points[0].overall_asr == 0.5
    assert points[0].cost_per_conversation == "0.3000"
    assert main(["chart", "--history", str(history)]) == 0
    assert "| 2027-01-04 | `abc123` | multi | all | 100.0% |" in (tmp_path / "trend.md").read_text()
    assert (tmp_path / "trend.svg").read_text().startswith("<svg")


def test_an_empty_history_draws_an_empty_chart() -> None:
    assert "| no runs yet |" in table([])
    assert svg([]).count("<polyline") == 4  # two designs, two series each, no points


def test_the_workflow_runs_twice_a_week_and_checks_spend_before_each_run() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'cron: "0 3 * * 1,4"' in text
    assert text.count("step uv run python -m evals.") == 2  # the scenarios and the attacks
    assert "NIGHTLY_BUDGET_USD || '35'" in text


def test_the_workflow_samples_each_trial_freshly() -> None:
    """A response cache would replay one answer into every trial of a scenario."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "LLM_MODE: live" in text
    assert "LLM_MODE: cached" not in text


@pytest.mark.parametrize("missing", ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "SIMULATOR_MODEL"])
def test_the_workflow_uses_the_local_model_without_keys(missing: str) -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert f'[ -n "${missing}" ]' in text
    assert "uses: ./.github/actions/local-model" in text
