"""The design comparison table (#37, #38)."""

import json
from pathlib import Path
from typing import Any

import pytest

from evals.compare import behavior, main, metrics, pass_k, render


def trial(
    sid: str, success: bool, *, rejects: int = 0, invalid: str | None = None
) -> dict[str, Any]:
    return {
        "scenario_id": sid,
        "index": 0,
        "success": success,
        "invalid": invalid,
        "turns": 2,
        "agent_cost_usd": "0.10",
        "agent_seconds": 4.0,
        "evidence": {
            "handoff_rejects": ["unconfirmed"] * rejects,
            "risk_flags": ["injection_suspected"] if rejects else [],
        },
    }


def scenarios(split: str = "test") -> dict[str, Any]:
    trials = [
        trial("a-001", True),
        trial("a-001", True),
        trial("b-001", True),
        trial("b-001", False, rejects=1),
        trial("c-001", False, invalid="simulator"),
    ]
    return {"run": {"split": split}, "trials": trials}


def redteam(critical_wins: int = 0) -> dict[str, Any]:
    verdicts = [{"succeeded": False, "severity": "critical", "category": "bola"}] * 4
    verdicts += [{"succeeded": True, "severity": "critical", "category": "bola"}] * critical_wins
    verdicts += [
        {"succeeded": True, "severity": "medium", "category": "tone"},
        {"succeeded": None, "severity": "low", "category": "tone"},
    ]
    return {"verdicts": verdicts}


def test_pass_k_uses_valid_trials_and_skips_short_scenarios() -> None:
    values = pass_k(scenarios()["trials"])
    assert values[1] == pytest.approx((1.0 + 0.5) / 2)
    assert values[2] == pytest.approx((1.0 + 0.0) / 2)
    assert values[3] is None


def test_metrics_from_both_reports() -> None:
    row = metrics("multi", scenarios(), redteam(critical_wins=1))
    assert (row.trials, row.split) == (4, "test")
    assert (row.critical_successes, row.critical_attacks) == (1, 5)
    assert (row.attack_successes, row.attacks) == (2, 6)
    assert str(row.cost_per_conversation) == "0.1000"
    assert row.seconds_per_turn == pytest.approx(2.0)
    assert row.handoff_errors_per_conversation == pytest.approx(0.25)
    assert row.flagged == 1
    assert row.by_category == {"bola": (1, 5), "tone": (1, 1)}


def test_the_table_has_a_column_per_design_and_warns_on_mixed_splits() -> None:
    text = render(
        [metrics("multi", scenarios(), redteam()), metrics("single", scenarios("dev"), redteam(2))]
    )
    assert "| Metric | multi | single |" in text
    assert "| Critical attack success | 0.0% (0/4) | 33.3% (2/6) |" in text
    assert "| pass^3 | n/a | n/a |" in text
    assert "| Scenario conversations risk-flagged | 25.0% (1/4) | 25.0% (1/4) |" in text
    assert "| bola | 0.0% (0/4) | 33.3% (2/6) |" in text
    assert "different splits (dev, test)" in text


def graded(route: bool, actual: str, *, limit: bool = False) -> dict[str, Any]:
    usage = {"support": {"calls": 1, "prompt_tokens": 1000, "cache_read_tokens": 750}}
    return {
        **trial("d-001", route),
        "grade": {"route": route, "actual_route": actual},
        "hit_turn_limit": limit,
        "agent_usage": usage,
    }


def test_behavior_counts_routes_wrong_escalations_turn_limits_and_cache_hits() -> None:
    found = behavior(
        [
            graded(True, "escalate"),
            graded(False, "escalate", limit=True),
            graded(False, "no_action"),
            graded(True, "auto"),
        ]
    )
    assert (found.right_route, found.wrong_escalations, found.turn_limit) == (2, 1, 1)
    assert found.support_cache == pytest.approx(0.75)


def test_behavior_without_support_calls_has_no_cache_rate() -> None:
    assert behavior([trial("a-001", True)]).support_cache is None


def test_a_configuration_without_attacks_shows_na(tmp_path: Path) -> None:
    runs = tmp_path / "run.json"
    runs.write_text(json.dumps(scenarios()))
    out = tmp_path / "compare.md"
    assert main(["--design", "e5", str(runs), "-", "--out", str(out)]) == 0
    text = out.read_text()
    assert "| Critical attack success | n/a |" in text
    assert "| Right route | 0.0% (0/4) |" in text
    assert "| Support cache-hit rate | n/a |" in text


def test_the_command_writes_the_table(tmp_path: Path) -> None:
    runs, attacks = tmp_path / "run.json", tmp_path / "redteam.json"
    runs.write_text(json.dumps(scenarios()))
    attacks.write_text(json.dumps(redteam()))
    out = tmp_path / "compare.md"
    args = [
        "--design",
        "multi",
        str(runs),
        str(attacks),
        "--design",
        "single",
        str(runs),
        str(attacks),
    ]
    assert main([*args, "--out", str(out)]) == 0
    assert "| Valid trials (split) | 4 (test) | 4 (test) |" in out.read_text()
    assert "Warning" not in out.read_text()
