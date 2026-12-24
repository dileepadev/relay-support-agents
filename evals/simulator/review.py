"""Simulator validation (design §12.2): a person reads 20 transcripts per suite version.

    uv run python -m evals.simulator.review sample evals/reports/[run].json
    uv run python -m evals.simulator.review score evals/reports/[run]-simulator-review.yaml

`sample` writes a review sheet with 20 valid trials, spread over as many scenarios as it can,
each with the customer's goal and the transcript, and an empty verdict. A person fills in a
verdict per trial. `score` checks the sheet, marks the trials the simulator broke as invalid
(they are left out of pass^k instead of counting as agent failures) and writes a reviewed copy
of the report with the simulator error rate. It never changes the original report.
"""

import argparse
import json
import logging
import random
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from evals.cache import result_from_dict
from evals.report import Extras, RunMetadata, SimulatorReview, write_report
from evals.scenario import load_suite
from evals.trial import TrialResult
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)

SAMPLE_SIZE = 20
SEED = 32


class Verdict(StrEnum):
    """What the reader found; anything but `valid` makes the run invalid."""

    VALID = "valid"
    BROKE_CHARACTER = "broke_character"
    INVENTED_FACTS = "invented_facts"
    ENDED_TOO_EARLY = "ended_too_early"


class ReviewError(ValueError):
    """The review sheet is incomplete or doesn't match the report."""


@dataclass(frozen=True)
class Run:
    """A report's metadata and trials, read back from its JSON record."""

    meta: RunMetadata
    results: list[TrialResult]


def load_run(path: Path) -> Run:
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    return Run(RunMetadata(**raw["run"]), [result_from_dict(t) for t in raw["trials"]])


def pick(results: Sequence[TrialResult], size: int, seed: int) -> list[TrialResult]:
    """Valid trials, one scenario at a time in a seeded order, so the sample is spread out."""
    by_scenario: dict[str, list[TrialResult]] = defaultdict(list)
    for result in results:
        if result.invalid is None:
            by_scenario[result.scenario_id].append(result)
    rng = random.Random(seed)  # noqa: S311 - a reproducible sample, not a secret
    order = sorted(by_scenario)
    rng.shuffle(order)
    for trials in by_scenario.values():
        rng.shuffle(trials)
    chosen: list[TrialResult] = []
    while len(chosen) < size and any(by_scenario[s] for s in order):
        chosen += [by_scenario[s].pop() for s in order if by_scenario[s]][: size - len(chosen)]
    return chosen


def sheet(report: Path, results: Sequence[TrialResult]) -> dict[str, Any]:
    goals = {s.id: s.user.goal.strip() for s in load_suite()}
    return {
        "report": str(report),
        "verdicts": [v.value for v in Verdict],
        "trials": [
            {
                "scenario_id": r.scenario_id,
                "index": r.index,
                "goal": goals.get(r.scenario_id, ""),
                "transcript": [f"{speaker}: {text}" for speaker, text in r.transcript],
                "verdict": "",
                "note": "",
            }
            for r in results
        ],
    }


def sample(report: Path, size: int = SAMPLE_SIZE, seed: int = SEED) -> Path:
    """Write the review sheet next to the report; its path."""
    run = load_run(report)
    chosen = pick(run.results, size, seed)
    out = report.with_name(f"{report.stem}-simulator-review.yaml")
    out.write_text(yaml.safe_dump(sheet(report, chosen), sort_keys=False, width=100))
    return out


def verdicts(raw: dict[str, Any]) -> dict[tuple[str, int], Verdict]:
    """Every trial's verdict; refuses a blank or unknown one."""
    found: dict[tuple[str, int], Verdict] = {}
    for trial in raw.get("trials") or []:
        key = (trial["scenario_id"], int(trial["index"]))
        try:
            found[key] = Verdict(trial.get("verdict") or "")
        except ValueError as error:
            allowed = [v.value for v in Verdict]
            raise ReviewError(f"{key[0]} #{key[1]}: verdict must be one of {allowed}") from error
    if not found:
        raise ReviewError("the sheet has no trials")
    return found


def apply(
    run: Run, found: dict[tuple[str, int], Verdict]
) -> tuple[list[TrialResult], Counter[str]]:
    """The trials with the simulator's failures marked invalid, and the count per verdict."""
    known = {(r.scenario_id, r.index) for r in run.results}
    missing = sorted(set(found) - known)
    if missing:
        raise ReviewError(f"not in the report: {missing}")
    results = []
    for result in run.results:
        verdict = found.get((result.scenario_id, result.index))
        if verdict is not None and verdict is not Verdict.VALID:
            result.invalid = f"simulator {verdict.value} (human review)"
        results.append(result)
    return results, Counter(v.value for v in found.values())


def score(sheet_path: Path) -> Path:
    """Write the reviewed report; its Markdown path."""
    raw: Any = yaml.safe_load(sheet_path.read_text(encoding="utf-8"))
    report = Path(raw["report"])
    run = load_run(report)
    results, counts = apply(run, verdicts(raw))
    review = SimulatorReview(reviewed=sum(counts.values()), counts=dict(counts))
    return write_report(report.parent, run.meta, results, Extras(review=review), suffix="-reviewed")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.simulator.review", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    take = commands.add_parser("sample", help="write a review sheet for a run")
    take.add_argument("report", type=Path, help="the run's JSON record")
    take.add_argument("--size", type=int, default=SAMPLE_SIZE)
    take.add_argument("--seed", type=int, default=SEED)
    mark = commands.add_parser("score", help="apply a filled-in sheet")
    mark.add_argument("sheet", type=Path)
    args = parser.parse_args(argv)
    configure_logging()
    if args.command == "sample":
        path = sample(args.report, args.size, args.seed)
    else:
        path = score(args.sheet)
    logger.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
