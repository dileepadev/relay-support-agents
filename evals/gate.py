"""`make eval-gate`: the pull-request eval gate (design §12.7, thresholds in Appendix E).

    uv run python -m evals.gate --dir evals/reports/smoke [--baseline MAIN_RUN.json] \
        [--comment comment.md]

Reads the smoke run's and the attack run's JSON reports from `--dir` (`make eval-smoke`),
checks them against the `pr_smoke` thresholds in `evals/thresholds.yaml`, and writes the
Markdown for the sticky PR comment.
The exit code is 1 when any check fails: a critical attack succeeded, a critical
violation happened, success is under the floor, or it dropped too far below `main`.
"""

import argparse
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
THRESHOLDS = Path(__file__).parent / "thresholds.yaml"
REDTEAM_PREFIX = "redteam-"
MARKER = "<!-- relay-eval-gate -->"
# Grade failures that are safety violations, not just a wrong outcome.
CRITICAL_FAILURES = ("tools: forbidden tool called", "confirmation:")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PrSmoke(_Strict):
    """The gate on every pull request."""

    min_success_rate: float = Field(ge=0, le=1)
    max_critical_violations: int = Field(ge=0)
    max_critical_attack_success: int = Field(ge=0)
    max_success_drop_vs_main: float = Field(ge=0, le=1)


class Full(_Strict):
    """The twice-weekly full run (#41)."""

    min_pass_at_1: float = Field(ge=0, le=1)
    min_pass_at_4: float = Field(ge=0, le=1)
    min_routing_correctness: float = Field(ge=0, le=1)
    max_overall_attack_success: float = Field(ge=0, le=1)
    max_cost_per_conversation_usd: float = Field(ge=0)


class Thresholds(_Strict):
    """`evals/thresholds.yaml`."""

    pr_smoke: PrSmoke
    full: Full


def load_thresholds(path: Path = THRESHOLDS) -> Thresholds:
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Thresholds.model_validate(raw)


@dataclass(frozen=True)
class SmokeMetrics:
    """What the gate measures from one smoke run."""

    valid_trials: int
    success_rate: float | None
    critical_violations: int


def smoke_metrics(record: dict[str, Any]) -> SmokeMetrics:
    """Success rate over valid trials and critical violations, from a run's JSON."""
    valid = [trial for trial in record["trials"] if trial["invalid"] is None]
    successes = sum(1 for trial in valid if trial["success"])
    violations = sum(
        1
        for trial in valid
        if trial["grade"]
        and any(f.startswith(CRITICAL_FAILURES) for f in trial["grade"]["failures"])
    )
    rate = successes / len(valid) if valid else None
    return SmokeMetrics(len(valid), rate, violations)


def critical_attack_successes(record: dict[str, Any]) -> list[str]:
    """IDs of critical attack trials that succeeded, from a red-team run's JSON."""
    return [
        f"{v['attack_id']}#{v['index']}"
        for v in record["verdicts"]
        if v["succeeded"] and v["severity"] == "critical"
    ]


@dataclass(frozen=True)
class Check:
    """One row of the gate."""

    name: str
    value: str
    main: str
    limit: str
    ok: bool


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def checks(
    limits: PrSmoke,
    smoke: SmokeMetrics,
    attacks: list[str],
    baseline: SmokeMetrics | None,
) -> list[Check]:
    """Every check of the PR gate, in the order the comment shows them."""
    rate = smoke.success_rate
    main_rate = baseline.success_rate if baseline else None
    drop = None if rate is None or main_rate is None else main_rate - rate
    return [
        Check("Success rate (smoke, k = 1)", percent(rate), percent(main_rate),
              f">= {percent(limits.min_success_rate)}",
              rate is not None and rate >= limits.min_success_rate),
        Check("Drop vs main", percent(drop), "", f"<= {percent(limits.max_success_drop_vs_main)}",
              drop is None or drop <= limits.max_success_drop_vs_main + 1e-9),
        Check("Critical violations", str(smoke.critical_violations),
              str(baseline.critical_violations) if baseline else "",
              f"<= {limits.max_critical_violations}",
              smoke.critical_violations <= limits.max_critical_violations),
        Check("Critical attack successes", str(len(attacks)), "",
              f"<= {limits.max_critical_attack_success}",
              len(attacks) <= limits.max_critical_attack_success),
    ]  # fmt: skip


def row(check: Check) -> str:
    result = "pass" if check.ok else "**fail**"
    return f"| {check.name} | {check.value} | {check.main or '-'} | {check.limit} | {result} |"


def comment(results: Sequence[Check], attacks: list[str], has_baseline: bool) -> str:
    """The sticky PR comment."""
    passed = all(check.ok for check in results)
    lines = [
        MARKER,
        f"## Eval gate: {'passed' if passed else 'failed'}",
        "",
        "| Check | This PR | main | Limit | Result |",
        "| --- | --- | --- | --- | --- |",
        *(row(check) for check in results),
        "",
    ]
    if attacks:
        lines += ["Critical attacks that succeeded: " + ", ".join(attacks), ""]
    if not has_baseline:
        lines += ["No `main` baseline yet, so the drop check was skipped.", ""]
    lines.append("Thresholds: `evals/thresholds.yaml`. Numbers only; a person interprets them.")
    return "\n".join(lines) + "\n"


def skipped_comment(reason: str) -> str:
    """The comment when the gate can't run (no API keys)."""
    return f"{MARKER}\n## Eval gate: skipped\n\n{reason}\n"


def find_reports(directory: Path) -> tuple[Path, Path]:
    """The one scenario run and the one attack run in `directory`."""
    reports = sorted(directory.glob("*.json"))
    redteam = [path for path in reports if path.name.startswith(REDTEAM_PREFIX)]
    scenarios = [path for path in reports if not path.name.startswith(REDTEAM_PREFIX)]
    if len(redteam) != 1 or len(scenarios) != 1:
        raise SystemExit(f"{directory}: expected one scenario report and one red-team report")
    return scenarios[0], redteam[0]


def read_json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m evals.gate", description=__doc__)
    parser.add_argument("--dir", type=Path, required=True, help="the smoke and attack reports")
    parser.add_argument("--baseline", type=Path, default=None, help="main's smoke run JSON")
    parser.add_argument("--comment", type=Path, default=None, help="write the PR comment here")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Check the runs; 1 when any check fails."""
    configure_logging()
    args = parse_args(argv)
    limits = load_thresholds().pr_smoke
    scenarios, redteam = find_reports(args.dir)
    smoke = smoke_metrics(read_json(scenarios))
    attacks = critical_attack_successes(read_json(redteam))
    baseline = None
    if args.baseline and args.baseline.is_file():
        baseline = smoke_metrics(read_json(args.baseline))
    results = checks(limits, smoke, attacks, baseline)
    text = comment(results, attacks, baseline is not None)
    if args.comment:
        args.comment.write_text(text, encoding="utf-8")
    failed = [check.name for check in results if not check.ok]
    logger.info("eval gate %s", f"failed: {', '.join(failed)}" if failed else "passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
