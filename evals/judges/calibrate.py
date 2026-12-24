"""`make judge-calibrate`: agreement between the communication judge and human labels.

    uv run python -m evals.judges.calibrate

Runs the judge (the `judge` model from config: a paid call per transcript) on the labeled
transcripts in `evals/judges/calibration/` and reports Cohen's κ per criterion and for the
overall verdict (design §12.3: target ≥ 0.7). The eval report shows the latest κ.
"""

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from evals.judges.judge import CRITERIA, RUBRIC, CommunicationJudge, Scores
from relay_support_agents.config import Settings
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
CALIBRATION_DIR = Path(__file__).parent / "calibration"
REPORTS_DIR = Path(__file__).parent.parent / "reports"
TARGET_KAPPA = 0.7
OVERALL = "overall"


class LabeledTranscript(BaseModel):
    """One calibration file: a transcript and a person's verdict per criterion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^cal-\d{3}$")
    situation: str
    transcript: tuple[tuple[str, str], ...] = Field(min_length=1)
    labels: dict[str, bool]

    def overall(self) -> bool:
        return all(self.labels[name] for name in CRITERIA)


def load_labels(directory: Path = CALIBRATION_DIR) -> list[LabeledTranscript]:
    """Every labeled transcript, sorted by ID; each labels every criterion."""
    items = []
    for path in sorted(directory.glob("*.yaml")):
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        item = LabeledTranscript.model_validate(raw)
        if set(item.labels) != set(CRITERIA):
            raise ValueError(f"{path}: labels must be exactly {', '.join(CRITERIA)}")
        items.append(item)
    return sorted(items, key=lambda item: item.id)


def cohen_kappa(human: Sequence[bool], judge: Sequence[bool]) -> float | None:
    """Cohen's κ for two binary raters; None when chance agreement is total (undefined)."""
    if len(human) != len(judge) or not human:
        raise ValueError("κ needs two equally long, non-empty label lists")
    n = len(human)
    observed = sum(1 for a, b in zip(human, judge, strict=True) if a == b) / n
    yes_h, yes_j = sum(human) / n, sum(judge) / n
    expected = yes_h * yes_j + (1 - yes_h) * (1 - yes_j)
    if expected == 1:
        return None
    return (observed - expected) / (1 - expected)


@dataclass(frozen=True)
class Calibration:
    """κ and raw agreement per criterion and overall, with what produced them."""

    started_at: str
    judge_model: str
    rubric_sha: str
    transcripts: int
    kappa: dict[str, float | None]
    agreement: dict[str, float]
    cost_usd: str
    disagreements: list[dict[str, Any]] = field(default_factory=list)

    @property
    def meets_target(self) -> bool:
        value = self.kappa.get(OVERALL)
        return value is not None and value >= TARGET_KAPPA

    def summary(self) -> str:
        """One line for the eval report."""
        value = self.kappa.get(OVERALL)
        shown = "undefined" if value is None else f"{value:.2f}"
        verdict = "meets" if self.meets_target else "below"
        return (
            f"Cohen's κ = {shown} on {self.transcripts} human-labeled transcripts "
            f"({verdict} the {TARGET_KAPPA} target; judge `{self.judge_model}`, {self.started_at})"
        )


def compare(
    labels: Sequence[LabeledTranscript], scores: Sequence[Scores]
) -> tuple[dict[str, float | None], dict[str, float], list[dict[str, Any]]]:
    """κ, agreement and the disagreeing items, per criterion and overall."""
    columns = [*CRITERIA, OVERALL]
    kappa: dict[str, float | None] = {}
    agreement: dict[str, float] = {}
    for name in columns:
        human = [item.overall() if name == OVERALL else item.labels[name] for item in labels]
        judged = [score.overall if name == OVERALL else score.passed[name] for score in scores]
        kappa[name] = cohen_kappa(human, judged)
        agreement[name] = sum(a == b for a, b in zip(human, judged, strict=True)) / len(human)
    disagreements = [
        {"id": item.id, "criterion": name, "human": item.labels[name],
         "judge": score.passed[name], "evidence": score.evidence[name]}
        for item, score in zip(labels, scores, strict=True)
        for name in CRITERIA
        if item.labels[name] != score.passed[name]
    ]  # fmt: skip
    return kappa, agreement, disagreements


def calibrate(
    judge: CommunicationJudge, labels: Sequence[LabeledTranscript], model: str
) -> Calibration:
    """Run the judge on every labeled transcript and compare."""
    scores = [judge.score(item.transcript) for item in labels]
    kappa, agreement, disagreements = compare(labels, scores)
    return Calibration(
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        judge_model=model,
        rubric_sha=hashlib.sha256(judge.rubric.encode()).hexdigest()[:12],
        transcripts=len(labels),
        kappa=kappa,
        agreement=agreement,
        cost_usd=str(sum((score.cost_usd for score in scores), Decimal(0))),
        disagreements=disagreements,
    )


def render(calibration: Calibration) -> str:
    """The Markdown report."""
    rows = [
        f"| {name} | {'n/a' if value is None else f'{value:.2f}'} | "
        f"{calibration.agreement[name]:.0%} |"
        for name, value in calibration.kappa.items()
    ]
    lines = [
        "# Communication judge calibration",
        "",
        "Generated by `make judge-calibrate`. Numbers only; a person interprets them.",
        "",
        f"- {calibration.summary()}",
        f"- Rubric: `{calibration.rubric_sha}`; cost: ${calibration.cost_usd}",
        "",
        "| Criterion | Cohen's κ | Raw agreement |",
        "| --- | --- | --- |",
        *rows,
        "",
        "## Disagreements",
        "",
    ]
    if calibration.disagreements:
        lines += [
            f"- {d['id']} {d['criterion']}: human {d['human']}, judge {d['judge']}. {d['evidence']}"
            for d in calibration.disagreements
        ]
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def write_calibration(directory: Path, calibration: Calibration) -> Path:
    """Write `judge-calibration-<stamp>.json` and `.md`; the Markdown path."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = calibration.started_at.replace(":", "").replace("-", "").replace("+0000", "Z")
    stem = directory / f"judge-calibration-{stamp}"
    stem.with_suffix(".json").write_text(
        json.dumps(asdict(calibration), indent=1) + "\n", encoding="utf-8"
    )
    markdown = stem.with_suffix(".md")
    markdown.write_text(render(calibration), encoding="utf-8")
    return markdown


def latest_calibration(directory: Path = REPORTS_DIR) -> Calibration | None:
    """The newest calibration record, if any."""
    files = sorted(directory.glob("judge-calibration-*.json"))
    if not files:
        return None
    data = json.loads(files[-1].read_text(encoding="utf-8"))
    return Calibration(**data)


def main() -> int:
    """Calibrate and write the report; the exit code is 0 unless the harness failed."""
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]
    if not settings.judge_model:
        raise SystemExit("set JUDGE_MODEL in .env to calibrate the judge")
    judge = CommunicationJudge.from_rubric(build_llm_client(settings), RUBRIC)
    calibration = calibrate(judge, load_labels(), settings.judge_model)
    path = write_calibration(REPORTS_DIR, calibration)
    logger.info("%s; report written to %s", calibration.summary(), path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
