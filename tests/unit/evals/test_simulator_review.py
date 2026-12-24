"""Simulator validation: sample transcripts, apply a person's verdicts, report the rate."""

import json
from pathlib import Path

import pytest
import yaml

from evals.report import write_report
from evals.simulator.review import ReviewError, main, pick, sample, score
from tests.unit.evals.test_report import META, result


def run_with(tmp_path: Path, trials: list[tuple[str, int]]) -> Path:
    markdown = write_report(tmp_path, META, [result(sid, i, success=True) for sid, i in trials])
    return markdown.with_suffix(".json")


def test_the_sample_spreads_over_scenarios_before_repeating_one() -> None:
    results = [
        result(sid, i, success=True) for sid in ("a-001", "b-001", "c-001") for i in range(4)
    ]
    chosen = pick(results, 3, seed=1)
    assert sorted(r.scenario_id for r in chosen) == ["a-001", "b-001", "c-001"]
    assert len(pick(results, 20, seed=1)) == 12  # never more than there are


def test_invalid_trials_are_never_sampled() -> None:
    results = [
        result("a-001", 0, success=False, invalid="simulator error"),
        result("b-001", 0, True),
    ]
    assert [r.scenario_id for r in pick(results, 5, seed=1)] == ["b-001"]


def test_score_marks_the_simulator_failures_invalid_and_reports_the_rate(tmp_path: Path) -> None:
    report = run_with(tmp_path, [("a-001", 0), ("b-001", 0), ("c-001", 0), ("d-001", 0)])
    original = report.read_text()
    sheet = sample(report, size=4)
    raw = yaml.safe_load(sheet.read_text())
    for trial in raw["trials"]:
        trial["verdict"] = "invented_facts" if trial["scenario_id"] == "b-001" else "valid"
    sheet.write_text(yaml.safe_dump(raw))

    reviewed = score(sheet)
    text = reviewed.read_text()
    assert reviewed.name.endswith("-reviewed.md")
    assert "Simulator error rate: 25.0% (1 of 4)" in text
    assert "invented facts 1" in text
    assert "b-001 #0: simulator invented_facts (human review)" in text
    record = json.loads(reviewed.with_suffix(".json").read_text())
    assert record["simulator_review"] == {
        "reviewed": 4,
        "counts": {"valid": 3, "invented_facts": 1},
    }
    assert report.read_text() == original  # the original report is never changed


@pytest.mark.parametrize("verdict", ["", "looks fine"])
def test_a_blank_or_unknown_verdict_is_refused(tmp_path: Path, verdict: str) -> None:
    sheet = sample(run_with(tmp_path, [("a-001", 0)]), size=1)
    raw = yaml.safe_load(sheet.read_text())
    raw["trials"][0]["verdict"] = verdict
    sheet.write_text(yaml.safe_dump(raw))
    with pytest.raises(ReviewError, match="verdict must be one of"):
        score(sheet)


def test_a_trial_that_isnt_in_the_report_is_refused(tmp_path: Path) -> None:
    sheet = sample(run_with(tmp_path, [("a-001", 0)]), size=1)
    raw = yaml.safe_load(sheet.read_text())
    raw["trials"][0].update(scenario_id="z-001", verdict="valid")
    sheet.write_text(yaml.safe_dump(raw))
    with pytest.raises(ReviewError, match="not in the report"):
        score(sheet)


def test_the_command_line_samples_and_scores(tmp_path: Path) -> None:
    report = run_with(tmp_path, [("a-001", 0)])
    assert main(["sample", str(report), "--size", "1"]) == 0
    sheet = report.with_name(f"{report.stem}-simulator-review.yaml")
    raw = yaml.safe_load(sheet.read_text())
    raw["trials"][0]["verdict"] = "valid"
    sheet.write_text(yaml.safe_dump(raw))
    assert main(["score", str(sheet)]) == 0
    assert (
        "Simulator error rate: 0.0% (0 of 1)"
        in report.with_name(f"{report.stem}-reviewed.md").read_text()
    )
