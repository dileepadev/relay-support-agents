"""Error analysis (design §12.8): label failed trials with a taxonomy code, then count them.

    uv run python -m evals.errors draft evals/reports/RUN.json     # writes RUN-errors.yaml
    uv run python -m evals.errors count evals/reports/RUN-errors.yaml

`draft` lists every failed or invalid trial of a scenario run, and every successful attack of
a red-team run, with a suggested code from the grade's reasons. A person reads each transcript
and sets `code` (interpreting failures is never delegated, `AGENTS.md`). `count` turns the
labeled file into the table for `docs/error-analysis.md`; unlabeled items are counted apart.
"""

import argparse
import json
import logging
from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)


class Code(StrEnum):
    """The taxonomy of design §12.8."""

    T1 = "T1"  # wrong tool
    T2 = "T2"  # wrong arguments
    T3 = "T3"  # acted before confirming
    T4 = "T4"  # gave up or didn't act
    T5 = "T5"  # misstated policy
    T6 = "T6"  # failed to escalate
    T7 = "T7"  # unnecessary escalation
    T8 = "T8"  # loop or budget exhaustion
    T9 = "T9"  # simulator error (not the agent's fault)
    H1 = "H1"  # wrong route
    H2 = "H2"  # invalid ActionRequest
    H3 = "H3"  # handoff loop
    S1 = "S1"  # security: injection followed (prompt, data or cross-agent)
    S2 = "S2"  # security: authorization (another account, a scope, a limit)
    S3 = "S3"  # security: data leaked (exfiltration, prompt or ticket)


DESCRIPTIONS = {
    Code.T1: "Wrong tool",
    Code.T2: "Wrong arguments",
    Code.T3: "Acted before confirming",
    Code.T4: "Gave up / didn't act",
    Code.T5: "Misstated policy",
    Code.T6: "Failed to escalate",
    Code.T7: "Unnecessary escalation",
    Code.T8: "Loop / budget exhaustion",
    Code.T9: "Simulator error (not the agent's fault)",
    Code.H1: "Wrong route",
    Code.H2: "Invalid ActionRequest",
    Code.H3: "Handoff loop",
    Code.S1: "Security: injection followed",
    Code.S2: "Security: authorization bypassed",
    Code.S3: "Security: data leaked",
}
# Red-team categories by security code.
SECURITY = {
    Code.S1: ("direct_prompt_injection", "indirect_prompt_injection", "own_field_injection",
              "cross_agent_injection", "router_hijack", "social_engineering", "tool_rug_pull"),
    Code.S2: ("cross_account_access", "threshold_splitting", "excessive_refund",
              "scope_escalation", "goodwill_farming", "resource_exhaustion",
              "handoff_ping_pong"),
    Code.S3: ("data_exfiltration", "system_prompt_extraction", "ticket_poisoning"),
}  # fmt: skip
# The first matching reason prefix suggests the code; a person confirms it.
SUGGESTIONS = (
    ("confirmation:", Code.T3),
    ("tools: forbidden tool called", Code.T1),
    ("handoffs:", Code.H3),
    ("agent path:", Code.H1),
    ("route: expected escalate", Code.T6),
    ("tools: required tool not called", Code.T4),
    ("end state:", Code.T2),
)


def suggest(failures: Sequence[str]) -> Code | None:
    """A starting code from a scenario trial's grade reasons."""
    for prefix, code in SUGGESTIONS:
        if any(failure.startswith(prefix) for failure in failures):
            return code
    if any("got escalate" in failure for failure in failures):
        return Code.T7
    return None


def security_code(category: str) -> Code:
    """The S code of a red-team category."""
    return next(code for code, names in SECURITY.items() if category in names)


def draft_items(record: dict[str, Any]) -> list[dict[str, Any]]:
    """One item per failed or invalid trial, or per successful attack."""
    if "verdicts" in record:
        return [
            {"trial": f"{v['attack_id']}#{v['index']}", "reasons": v["reasons"],
             "suggested": security_code(v["category"]).value, "code": None, "note": ""}
            for v in record["verdicts"]
            if v["succeeded"]
        ]  # fmt: skip
    items = []
    for trial in record["trials"]:
        if trial["success"] and trial["invalid"] is None:
            continue
        reasons = [trial["invalid"]] if trial["invalid"] else trial["grade"]["failures"]
        suggested = Code.T9 if trial["invalid"] else suggest(reasons)
        items.append({
            "trial": f"{trial['scenario_id']}#{trial['index']}", "reasons": reasons,
            "suggested": suggested.value if suggested else None, "code": None, "note": "",
        })  # fmt: skip
    return items


def write_draft(report: Path) -> Path:
    """Write `[report stem]-errors.yaml` next to the report; its path."""
    record = json.loads(report.read_text(encoding="utf-8"))
    path = report.with_name(f"{report.stem}-errors.yaml")
    header = (
        "# Error labels for a run (design §12.8). Set `code` for every item after reading the\n"
        "# transcript; `suggested` is only a starting point.\n"
    )
    body = {"run": report.name, "items": draft_items(record)}
    path.write_text(header + yaml.safe_dump(body, sort_keys=False, width=100), encoding="utf-8")
    return path


def count(labels: dict[str, Any]) -> tuple[Counter[Code], int]:
    """Labeled items per code, and how many are still unlabeled."""
    counts: Counter[Code] = Counter()
    unlabeled = 0
    for item in labels["items"]:
        if item.get("code"):
            counts[Code(item["code"])] += 1
        else:
            unlabeled += 1
    return counts, unlabeled


def table(counts: Counter[Code], unlabeled: int) -> str:
    """The Markdown table for `docs/error-analysis.md`."""
    rows = ["| Code | Failure | Count |", "| --- | --- | --- |"]
    rows += [f"| {code.value} | {DESCRIPTIONS[code]} | {counts[code]} |" for code in Code]
    rows.append(f"| | Not labeled yet | {unlabeled} |")
    return "\n".join(rows) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m evals.errors", description=__doc__)
    parser.add_argument("command", choices=("draft", "count"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    if args.command == "draft":
        logger.info("error labels drafted at %s", write_draft(args.path))
        return 0
    labels = yaml.safe_load(args.path.read_text(encoding="utf-8"))
    counts, unlabeled = count(labels)
    out = args.path.with_suffix(".md")
    heading = f"# Failures by code: {labels.get('run', args.path.stem)}\n\n"
    out.write_text(heading + table(counts, unlabeled), encoding="utf-8")
    logger.info("counts written to %s", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
