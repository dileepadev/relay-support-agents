"""Trial results on disk: a cache for repeated runs and the run's JSON record."""

import hashlib
import json
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.grade import ActualRoute, Grade
from evals.trajectory import ToolRecord
from evals.trial import TrialResult, TrialSpec
from relay_support_agents.agents.metering import RoleUsage


def usage_to_dict(used: RoleUsage) -> dict[str, Any]:
    """A role's usage as JSON; the cost as a string, like every other amount here."""
    return {**asdict(used), "cost_usd": str(used.cost_usd)}


def usage_from(data: dict[str, Any]) -> RoleUsage:
    """Older caches have no cost per role: it reads as zero."""
    return RoleUsage(**{**data, "cost_usd": Decimal(str(data.get("cost_usd", "0")))})


def result_to_dict(result: TrialResult) -> dict[str, Any]:
    """A JSON-ready dict; money as strings so nothing is rounded."""
    grade = result.grade
    return {
        "scenario_id": result.scenario_id,
        "index": result.index,
        "success": result.success,
        "grade": None
        if grade is None
        else {
            "end_state": grade.end_state,
            "tools": grade.tools,
            "route": grade.route,
            "confirmation": grade.confirmation,
            "agent_path": grade.agent_path,
            "handoffs": grade.handoffs,
            "actual_route": grade.actual_route.value,
            "failures": list(grade.failures),
        },
        "turns": result.turns,
        "hit_turn_limit": result.hit_turn_limit,
        "agent_cost_usd": str(result.agent_cost_usd),
        "simulator_cost_usd": str(result.simulator_cost_usd),
        "tool_calls": [[c.turn, c.agent, c.name, c.code] for c in result.tool_calls],
        "transcript": [list(line) for line in result.transcript],
        "unexpected_approvals": result.unexpected_approvals,
        "invalid": result.invalid,
        "agent_usage": {
            role: usage_to_dict(used) for role, used in sorted(result.agent_usage.items())
        },
        "evidence": result.evidence,
        "agent_seconds": result.agent_seconds,
    }


def result_from_dict(data: dict[str, Any]) -> TrialResult:
    """The inverse of `result_to_dict`."""
    raw = data["grade"]
    grade = (
        None
        if raw is None
        else Grade(
            end_state=raw["end_state"],
            tools=raw["tools"],
            route=raw["route"],
            confirmation=raw["confirmation"],
            agent_path=raw["agent_path"],
            handoffs=raw["handoffs"],
            actual_route=ActualRoute(raw["actual_route"]),
            failures=tuple(raw["failures"]),
        )
    )
    return TrialResult(
        scenario_id=data["scenario_id"],
        index=data["index"],
        success=data["success"],
        grade=grade,
        turns=data["turns"],
        hit_turn_limit=data["hit_turn_limit"],
        agent_cost_usd=Decimal(data["agent_cost_usd"]),
        simulator_cost_usd=Decimal(data["simulator_cost_usd"]),
        tool_calls=[ToolRecord(*call) for call in data["tool_calls"]],
        transcript=[(speaker, text) for speaker, text in data["transcript"]],
        unexpected_approvals=data["unexpected_approvals"],
        invalid=data["invalid"],
        agent_usage={role: usage_from(used) for role, used in data.get("agent_usage", {}).items()},
        evidence=data.get("evidence", {}),
        agent_seconds=data.get("agent_seconds", 0.0),
    )


class TrialCache:
    """One JSON file per trial, under a key for the code, config, agent and simulator.

    Invalid runs are kept under their own name: a normal run ignores them, so they run
    again, but a sharded run's last job (`--cache-only`, #41) needs every trial.
    """

    def __init__(self, directory: Path, key: str) -> None:
        self._directory = directory / key

    def _path(self, spec: TrialSpec, *, invalid: bool = False) -> Path:
        scenario = hashlib.sha256(spec.scenario.model_dump_json().encode()).hexdigest()[:12]
        suffix = ".invalid.json" if invalid else ".json"
        return self._directory / f"{spec.scenario.id}-{scenario}-{spec.index}{suffix}"

    def get(self, spec: TrialSpec, *, include_invalid: bool = False) -> TrialResult | None:
        """The stored result, if this exact trial ran before (invalid ones only if asked)."""
        for invalid in (False, True) if include_invalid else (False,):
            path = self._path(spec, invalid=invalid)
            if path.exists():
                return result_from_dict(json.loads(path.read_text(encoding="utf-8")))
        return None

    def put(self, spec: TrialSpec, result: TrialResult) -> None:
        """Store a result."""
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._path(spec, invalid=result.invalid is not None)
        path.write_text(json.dumps(result_to_dict(result), indent=1), encoding="utf-8")
