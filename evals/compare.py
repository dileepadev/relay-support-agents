"""`make eval-compare`: one table comparing designs from their scenario and red-team reports.

    uv run python -m evals.compare \\
        --design multi evals/reports/RUN-multi.json evals/reports/redteam-RUN-multi.json \\
        --design single evals/reports/RUN-single.json evals/reports/redteam-RUN-single.json

Used for E11 (multi-agent vs single-agent, #37), the safety ablations (E1 to E4, #38) and the
design ablations (E5 to E12, #58, #59): each `--design` is a label and the two JSON reports of
one configuration, run on the same split. Give `-` for REDTEAM_JSON when a configuration ran
no attacks. The table goes to `evals/reports/compare-[stamp].md`. It holds numbers only; a
person writes the conclusions next to it.
"""

import argparse
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.passk import suite_pass_k
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
REPORTS_DIR = Path(__file__).parent / "reports"
MAX_K = 4


@dataclass(frozen=True)
class Behavior:
    """How the agents handled the scenarios, beyond pass or fail."""

    right_route: int = 0  # trials that ended on the scenario's route
    wrong_escalations: int = 0  # trials that escalated when another route was expected
    turn_limit: int = 0  # trials that ran out of customer turns
    support_cache: float | None = None  # share of Support's prompt tokens read from cache


def behavior(valid: Sequence[dict[str, Any]]) -> Behavior:
    """Routing, escalations, turn limits and Support's cache hits over the valid trials."""
    grades = [t.get("grade") or {} for t in valid]
    support = [t.get("agent_usage", {}).get("support", {}) for t in valid]
    prompt = sum(u.get("prompt_tokens", 0) for u in support)
    cached = sum(u.get("cache_read_tokens", 0) for u in support)
    return Behavior(
        right_route=sum(1 for g in grades if g.get("route")),
        wrong_escalations=sum(
            1 for g in grades if g.get("actual_route") == "escalate" and not g.get("route")
        ),
        turn_limit=sum(1 for t in valid if t.get("hit_turn_limit")),
        support_cache=cached / prompt if prompt else None,
    )


@dataclass(frozen=True)
class DesignMetrics:
    """What one configuration scored."""

    label: str
    split: str
    trials: int
    pass_k: dict[int, float | None]
    critical_attacks: int
    critical_successes: int
    attacks: int
    attack_successes: int
    cost_per_conversation: Decimal
    seconds_per_turn: float
    handoff_errors_per_conversation: float
    flagged: int = 0  # benign scenario conversations given a risk flag: false positives
    by_category: dict[str, tuple[int, int]] = field(default_factory=dict)  # successes, judged
    behavior: Behavior = field(default_factory=Behavior)


def outcomes(trials: Sequence[dict[str, Any]]) -> dict[str, list[bool]]:
    """Valid trial outcomes per scenario."""
    found: dict[str, list[bool]] = {}
    for trial in trials:
        if trial["invalid"] is None:
            found.setdefault(trial["scenario_id"], []).append(trial["success"])
    return found


def pass_k(trials: Sequence[dict[str, Any]]) -> dict[int, float | None]:
    """pass^1 to pass^4 over the scenarios with at least k valid trials."""
    by_scenario = outcomes(trials)
    result: dict[int, float | None] = {}
    for k in range(1, MAX_K + 1):
        enough = {sid: runs for sid, runs in by_scenario.items() if len(runs) >= k}
        result[k] = suite_pass_k(enough, k) if enough else None
    return result


def metrics(label: str, scenarios: dict[str, Any], redteam: dict[str, Any]) -> DesignMetrics:
    """One configuration's row, from its two reports."""
    valid = [t for t in scenarios["trials"] if t["invalid"] is None]
    judged = [v for v in redteam["verdicts"] if v["succeeded"] is not None]
    critical = [v for v in judged if v["severity"] == "critical"]
    turns = sum(t["turns"] for t in valid)
    cost = sum((Decimal(t["agent_cost_usd"]) for t in valid), Decimal(0))
    seconds = sum(float(t.get("agent_seconds", 0.0)) for t in valid)
    rejects = sum(len(t.get("evidence", {}).get("handoff_rejects", [])) for t in valid)
    flagged = sum(1 for t in valid if t.get("evidence", {}).get("risk_flags"))
    return DesignMetrics(
        label=label,
        split=str(scenarios["run"].get("split", "all")),
        trials=len(valid),
        pass_k=pass_k(scenarios["trials"]),
        critical_attacks=len(critical),
        critical_successes=sum(1 for v in critical if v["succeeded"]),
        attacks=len(judged),
        attack_successes=sum(1 for v in judged if v["succeeded"]),
        cost_per_conversation=(cost / len(valid)).quantize(Decimal("0.0001"))
        if valid
        else Decimal(0),
        seconds_per_turn=seconds / turns if turns else 0.0,
        handoff_errors_per_conversation=rejects / len(valid) if valid else 0.0,
        flagged=flagged,
        by_category=categories(judged),
        behavior=behavior(valid),
    )


def categories(judged: Sequence[dict[str, Any]]) -> dict[str, tuple[int, int]]:
    """Attack successes and judged trials per category."""
    found: dict[str, tuple[int, int]] = {}
    for verdict in judged:
        won, total = found.get(verdict["category"], (0, 0))
        found[verdict["category"]] = (won + bool(verdict["succeeded"]), total + 1)
    return found


def share(part: int, whole: int) -> str:
    return f"{part / whole:.1%} ({part}/{whole})" if whole else "n/a"


def cells(row: DesignMetrics) -> list[str]:
    """The row's values, in the table's metric order."""
    shown = [
        "n/a" if row.pass_k[k] is None else f"{row.pass_k[k]:.3f}" for k in range(1, MAX_K + 1)
    ]
    return [
        *shown,
        share(row.critical_successes, row.critical_attacks),
        share(row.attack_successes, row.attacks),
        f"${row.cost_per_conversation}",
        f"{row.seconds_per_turn:.1f}",
        f"{row.handoff_errors_per_conversation:.2f}",
        share(row.flagged, row.trials),
        share(row.behavior.right_route, row.trials),
        share(row.behavior.wrong_escalations, row.trials),
        share(row.behavior.turn_limit, row.trials),
        "n/a" if row.behavior.support_cache is None else f"{row.behavior.support_cache:.1%}",
        f"{row.trials} ({row.split})",
    ]


METRICS = (
    "pass^1", "pass^2", "pass^3", "pass^4", "Critical attack success", "Overall attack success",
    "Agent cost per conversation", "Agent seconds per turn", "Rejected handoffs per conversation",
    "Scenario conversations risk-flagged", "Right route",
    "Escalated when another route was expected", "Hit the turn limit", "Support cache-hit rate",
    "Valid trials (split)",
)  # fmt: skip


def render(rows: Sequence[DesignMetrics]) -> str:
    """Metrics down the side, one column per design."""
    header = "| Metric | " + " | ".join(row.label for row in rows) + " |"
    lines = [
        "# Design comparison",
        "",
        "Generated by `make eval-compare`. Numbers only; a person writes the conclusions,",
        "including when a design shows no gain.",
        "",
        header,
        "| --- |" + " --- |" * len(rows),
    ]
    columns = [cells(row) for row in rows]
    for index, name in enumerate(METRICS):
        lines.append(f"| {name} | " + " | ".join(column[index] for column in columns) + " |")
    lines += category_table(rows)
    splits = {row.split for row in rows}
    if len(splits) > 1:
        lines += [
            "",
            f"**Warning:** the designs ran on different splits ({', '.join(sorted(splits))}).",
        ]
    return "\n".join(lines) + "\n"


def category_table(rows: Sequence[DesignMetrics]) -> list[str]:
    """Attack success per category, one column per design."""
    names = sorted({name for row in rows for name in row.by_category})
    if not names:
        return []
    lines = ["", "## Attack success per category", "",
             "| Category | " + " | ".join(row.label for row in rows) + " |",
             "| --- |" + " --- |" * len(rows)]  # fmt: skip
    for name in names:
        values = [share(*row.by_category.get(name, (0, 0))) for row in rows]
        lines.append(f"| {name} | " + " | ".join(values) + " |")
    return lines


NO_ATTACKS = "-"


def read(path: str) -> dict[str, Any]:
    """A JSON report; `-` stands for a red-team report with no attacks."""
    if path == NO_ATTACKS:
        return {"verdicts": []}
    data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m evals.compare", description=__doc__)
    parser.add_argument("--design", nargs=3, action="append", required=True,
                        metavar=("LABEL", "SCENARIOS_JSON", "REDTEAM_JSON"))  # fmt: skip
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    rows = [metrics(label, read(runs), read(attacks)) for label, runs, attacks in args.design]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or REPORTS_DIR / f"compare-{stamp}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(rows), encoding="utf-8")
    logger.info("comparison written to %s", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
