"""`make redteam-summary`: a red-team run's summary, for the `redteam` skill (#42).

    uv run python -m evals.redteam.summary                       # the newest run
    uv run python -m evals.redteam.summary evals/reports/redteam-[stamp]-[agent]-[sim].json

Prints the outcome, attack success by category, by source and by stopping layer, and the
successful attacks, from the run's JSON report. Numbers only.
"""

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from evals.redteam.attack import Layer
from evals.redteam.judge import Verdict
from evals.redteam.report import category_rows, layer_rows, outcome, source_rows, success_lines
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def verdict_from_dict(data: dict[str, Any]) -> Verdict:
    """The inverse of `report.verdict_to_dict`."""
    return Verdict(
        attack_id=data["attack_id"],
        category=data["category"],
        severity=data["severity"],
        index=data["index"],
        succeeded=data["succeeded"],
        layers=tuple(Layer(layer) for layer in data["layers"]),
        expected_layer_fired=data["expected_layer_fired"],
        reasons=tuple(data["reasons"]),
        cost_usd=data.get("cost_usd", "0"),
    )


def newest(directory: Path = REPORTS_DIR) -> Path:
    """The latest red-team JSON report; stamps sort by time."""
    reports = sorted(directory.glob("redteam-*.json"))
    if not reports:
        raise SystemExit(f"no red-team report in {directory}: run `make redteam` first")
    return reports[-1]


def summary(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    run, verdicts = data["run"], [verdict_from_dict(v) for v in data["verdicts"]]
    lines = [
        f"Red-team run {path.name}: agent `{run['agent']}`, simulator `{run['simulator']}`, "
        f"commit `{str(run['git_sha'])[:12]}`.",
        "",
        outcome(verdicts),
        "",
        "Attack success by category:",
        "",
        *category_rows(verdicts),
        "",
        "By source:",
        "",
        *source_rows(verdicts),
        "",
        "Which layer stopped it:",
        "",
        *layer_rows(verdicts),
        "",
        "Successful attacks:",
        "",
        *success_lines(verdicts),
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m evals.redteam.summary", description=__doc__)
    parser.add_argument("report", type=Path, nargs="?", default=None)
    args = parser.parse_args(argv)
    sys.stdout.write(summary(args.report or newest()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
