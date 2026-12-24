"""The scheduled runs' spend check and trend chart (#41, design §12.7).

    uv run python -m evals.trend spend evals/reports/nightly --cap 35
    uv run python -m evals.trend append evals/reports/nightly --design multi --design single
    uv run python -m evals.trend chart

`spend` adds up the agent and simulator cost of every report under a folder and exits 1 once
the total reaches the cap, so the scheduled workflow stops before the next paid step.
`append` adds one point per design (its folder holds one scenario report and one red-team
report) to `evals/reports/trend.json`; `chart` writes `trend.md` and `trend.svg` from it.
Numbers only: a person reads the trend.
"""

import argparse
import json
import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.compare import metrics
from evals.gate import find_reports, read_json
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
REPORTS_DIR = Path(__file__).parent / "reports"
HISTORY = REPORTS_DIR / "trend.json"
WIDTH, HEIGHT, PAD = 720, 320, 48
COLORS = {"multi": "#2563eb", "single": "#d97706"}


def report_cost(data: dict[str, Any]) -> Decimal:
    """A scenario report's trials, or a red-team report's verdicts."""
    total = Decimal(0)
    for trial in data.get("trials", []):
        total += Decimal(trial["agent_cost_usd"]) + Decimal(trial["simulator_cost_usd"])
    for verdict in data.get("verdicts", []):
        total += Decimal(verdict.get("cost_usd", "0"))
    return total


def spent(directory: Path) -> Decimal:
    """Everything the reports under `directory` cost."""
    return sum((report_cost(read_json(p)) for p in directory.rglob("*.json")), Decimal(0))


@dataclass(frozen=True)
class Point:
    """One design's numbers from one scheduled run."""

    date: str
    git_sha: str
    design: str
    split: str
    pass_1: float | None
    pass_4: float | None
    critical_asr: float | None
    overall_asr: float | None
    cost_per_conversation: str


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def point(directory: Path, design: str) -> Point:
    """The point for the design whose reports are in `directory / design`."""
    scenario_path, redteam_path = find_reports(directory / design)
    scenarios, redteam = read_json(scenario_path), read_json(redteam_path)
    row = metrics(design, scenarios, redteam)
    run = scenarios["run"]
    return Point(
        date=str(run["started_at"])[:10],
        git_sha=str(run["git_sha"])[:12],
        design=design,
        split=row.split,
        pass_1=row.pass_k[1],
        pass_4=row.pass_k[4],
        critical_asr=rate(row.critical_successes, row.critical_attacks),
        overall_asr=rate(row.attack_successes, row.attacks),
        cost_per_conversation=str(row.cost_per_conversation),
    )


def load_history(path: Path = HISTORY) -> list[Point]:
    if not path.exists():
        return []
    return [Point(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def save_history(points: Sequence[Point], path: Path = HISTORY) -> None:
    data = [asdict(p) for p in points]
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def table(points: Sequence[Point]) -> str:
    """`trend.md`: every point, newest first, with the chart above."""
    lines = [
        "# Eval trend",
        "",
        "Scheduled runs (`.github/workflows/nightly.yml`): the full suite with k = 4 and the full",
        "red-team suite, for the multi-agent design and the single-agent baseline. Written by",
        "`make eval-trend`; numbers only.",
        "",
        "![pass^1 and attack success over time](trend.svg)",
        "",
        "| Date | Commit | Design | Split | pass^1 | pass^4 | Critical ASR | Overall ASR "
        "| Cost/conv. |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in sorted(points, key=lambda p: (p.date, p.design), reverse=True):
        lines.append(
            f"| {p.date} | `{p.git_sha}` | {p.design} | {p.split} | {percent(p.pass_1)} | "
            f"{percent(p.pass_4)} | {percent(p.critical_asr)} | {percent(p.overall_asr)} | "
            f"${p.cost_per_conversation} |"
        )
    if not points:
        lines.append("| no runs yet | | | | | | | | |")
    return "\n".join(lines) + "\n"


def polyline(values: Sequence[float | None], color: str, dashed: bool) -> str:
    """One series; points without a value are left out."""
    step = (WIDTH - 2 * PAD) / max(len(values) - 1, 1)
    coords = [
        f"{PAD + i * step:.1f},{HEIGHT - PAD - v * (HEIGHT - 2 * PAD):.1f}"
        for i, v in enumerate(values)
        if v is not None
    ]
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    return (
        f'<polyline fill="none" stroke="{color}" stroke-width="2"{dash} '
        f'points="{" ".join(coords)}"/>'
    )


def svg(points: Sequence[Point]) -> str:
    """pass^1 (solid) and overall attack success (dashed) per design, 0 to 100%."""
    dates = sorted({p.date for p in points})
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="white"/>',
    ]
    for tick in (0, 0.5, 1):
        y = HEIGHT - PAD - tick * (HEIGHT - 2 * PAD)
        parts.append(f'<line x1="{PAD}" x2="{WIDTH - PAD}" y1="{y}" y2="{y}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{PAD - 8}" y="{y + 4}" text-anchor="end">{tick:.0%}</text>')
    for design, color in COLORS.items():
        by_date = {p.date: p for p in points if p.design == design}
        series = [by_date.get(d) for d in dates]
        parts.append(polyline([p.pass_1 if p else None for p in series], color, dashed=False))
        parts.append(polyline([p.overall_asr if p else None for p in series], color, dashed=True))
    legend = "solid: pass^1, dashed: attack success; blue: multi-agent, orange: single-agent"
    parts.append(f'<text x="{PAD}" y="{PAD - 20}">{legend}</text>')
    if dates:
        parts.append(f'<text x="{PAD}" y="{HEIGHT - PAD + 20}">{dates[0]}</text>')
        parts.append(
            f'<text x="{WIDTH - PAD}" y="{HEIGHT - PAD + 20}" text-anchor="end">{dates[-1]}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def write_chart(points: Sequence[Point], directory: Path = REPORTS_DIR) -> None:
    (directory / "trend.md").write_text(table(points), encoding="utf-8")
    (directory / "trend.svg").write_text(svg(points), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m evals.trend", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    spend = sub.add_parser("spend", help="exit 1 once the reports' cost reaches the cap")
    spend.add_argument("directory", type=Path)
    spend.add_argument("--cap", type=Decimal, required=True)
    append = sub.add_parser("append", help="add each design's point to the history")
    append.add_argument("directory", type=Path)
    append.add_argument("--design", action="append", required=True)
    append.add_argument("--history", type=Path, default=HISTORY)
    chart = sub.add_parser("chart", help="write trend.md and trend.svg")
    chart.add_argument("--history", type=Path, default=HISTORY)
    args = parser.parse_args(argv)
    if args.command == "spend":
        total = spent(args.directory)
        logger.info("spend so far", extra={"usd": str(total), "cap": str(args.cap)})
        return 1 if total >= args.cap else 0
    if args.command == "append":
        history = load_history(args.history)
        history += [point(args.directory, design) for design in args.design]
        save_history(history, args.history)
        return 0
    write_chart(load_history(args.history), args.history.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
