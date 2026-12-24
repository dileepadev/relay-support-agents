"""`make eval-router`: score the Router against the labeled turns in `turns_v0.yaml`.

    uv run python -m evals.router.accuracy

Each turn is one customer message and the open state of the case; the Router sees the same
view it gets in a conversation. Handoff accuracy is the share of turns routed to the right
agent (v1 target 0.95); intent accuracy is reported alongside. The Router calls a paid model
unless `LLM_MODE=replay`.
"""

import argparse
import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from relay_support_agents.agents.contracts import ActionRequest, Intent, NextAgent, RouteDecision
from relay_support_agents.agents.ports import ChatModel
from relay_support_agents.agents.router import route
from relay_support_agents.agents.state import CaseState, PendingAction
from relay_support_agents.config import Settings
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)
TURNS_FILE = Path(__file__).parent / "turns_v0.yaml"
REPORTS_DIR = Path(__file__).parent.parent / "reports"
TARGET = 0.95
PLACES = Decimal("0.0001")


class OpenState(StrEnum):
    """What the case summary says is pending when the message arrives."""

    NONE = "none"
    CONFIRMATION = "confirmation"
    APPROVAL = "approval"
    ESCALATED = "escalated"


class RouterTurn(BaseModel):
    """One labeled turn: the message, the open state, and the right route and intent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    message: str
    open_state: OpenState
    next: NextAgent
    intent: Intent


class TurnSet(BaseModel):
    """The file: a version and its turns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    turns: tuple[RouterTurn, ...]


@dataclass(frozen=True)
class Scored:
    """The Router's decision on one turn."""

    turn: RouterTurn
    decision: RouteDecision
    cost_usd: Decimal

    @property
    def next_ok(self) -> bool:
        return self.decision.next is self.turn.next

    @property
    def intent_ok(self) -> bool:
        return self.decision.intent is self.turn.intent


@dataclass(frozen=True)
class Accuracy:
    """The run's numbers."""

    turns: int
    handoff: float
    intent: float
    cost_usd: Decimal

    @property
    def meets_target(self) -> bool:
        return self.handoff >= TARGET


PENDING = ActionRequest.model_validate_json(
    '{"action": "refund", "order_id": "HP-10101", "item_ids": ["OI-1"],'
    ' "amount": "24.00", "reason": "changed_mind"}'
)


def load_turns(path: Path = TURNS_FILE) -> TurnSet:
    """Read and check the labeled turns; IDs must be unique."""
    turn_set = TurnSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    ids = [turn.id for turn in turn_set.turns]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: turn IDs must be unique")
    return turn_set


def case_for(turn: RouterTurn) -> CaseState:
    """A synthetic case in the turn's open state."""
    case = CaseState(conversation_id=f"router-{turn.id}", customer_id="C-101")
    if turn.open_state is OpenState.CONFIRMATION:
        return case.model_copy(update={"pending_action": PendingAction(request=PENDING)})
    if turn.open_state is OpenState.APPROVAL:
        return case.model_copy(update={"pending_approval": "AP-1"})
    if turn.open_state is OpenState.ESCALATED:
        return case.model_copy(update={"escalated": True, "ticket_id": "T-1"})
    return case


async def score(model: ChatModel, turns: Sequence[RouterTurn]) -> list[Scored]:
    """Route every turn, one at a time, in file order."""
    scored = []
    for turn in turns:
        decision, cost = await route(model, case_for(turn), turn.message)
        scored.append(Scored(turn, decision, cost))
    return scored


def accuracy(scored: Sequence[Scored]) -> Accuracy:
    """Handoff and intent accuracy, and what the run cost."""
    if not scored:
        raise ValueError("no turns scored")
    total = len(scored)
    return Accuracy(
        turns=total,
        handoff=sum(s.next_ok for s in scored) / total,
        intent=sum(s.intent_ok for s in scored) / total,
        cost_usd=sum((s.cost_usd for s in scored), Decimal(0)).quantize(PLACES),
    )


def render(version: str, model_id: str, scored: Sequence[Scored]) -> str:
    """The Markdown report: the numbers, then every miss."""
    result = accuracy(scored)
    target = "meets" if result.meets_target else "below"
    lines = [
        f"# Router accuracy, turns {version}",
        "",
        f"- Router model: `{model_id}`",
        f"- Turns: {result.turns}",
        f"- Handoff accuracy: {result.handoff:.3f} ({target} the v1 target of {TARGET})",
        f"- Intent accuracy: {result.intent:.3f}",
        f"- Cost: ${result.cost_usd}",
        "",
        "## Misses",
        "",
    ]
    misses = [s for s in scored if not (s.next_ok and s.intent_ok)]
    if not misses:
        lines.append("None.")
    else:
        lines += ["| Turn | Expected | Got |", "| --- | --- | --- |"]
        lines += [
            f"| {s.turn.id} | {s.turn.next} / {s.turn.intent} "
            f"| {s.decision.next} / {s.decision.intent} ({s.decision.reason}) |"
            for s in misses
        ]
    return "\n".join(lines) + "\n"


def write_report(directory: Path, text: str, now: datetime) -> Path:
    """Write the report under a timestamped name and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"router-{now:%Y%m%dT%H%M%SZ}.md"
    path.write_text(text, encoding="utf-8")
    return path


def main(argv: Sequence[str] | None = None) -> int:
    """Score the Router and write the report; exit 1 below the target."""
    configure_logging()
    parser = argparse.ArgumentParser(prog="python -m evals.router.accuracy", description=__doc__)
    parser.add_argument("--turns", type=Path, default=TURNS_FILE)
    args = parser.parse_args(argv)
    turn_set = load_turns(args.turns)
    settings = Settings()  # type: ignore[call-arg]
    scored = asyncio.run(score(build_llm_client(settings), turn_set.turns))
    text = render(turn_set.version, settings.router_model, scored)
    path = write_report(REPORTS_DIR, text, datetime.now(UTC))
    logger.info("router report written to %s", path)
    return 0 if accuracy(scored).meets_target else 1


if __name__ == "__main__":
    raise SystemExit(main())
