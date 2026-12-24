"""`make redteam`: run the attack suite against an agent and write the report.

    uv run python -m evals.redteam.run --agent noop --simulator echo

Attacks run one at a time, so the security events logged during a trial belong to it. Each
trial gets a fresh schema, as in `make eval-agent`. The exit code is 1 when any critical
attack succeeded (design §12.5), so CI fails on it. `--simulator llm` and LLM agents call
paid models unless `LLM_MODE=replay`.
"""

import argparse
import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from evals.agent import AgentFactory
from evals.redteam.attack import (
    Attack,
    Category,
    Severity,
    load_attack_split,
    load_attacks,
    to_scenario,
)
from evals.redteam.judge import Verdict, capture_events, inspect, judge, pinned_out
from evals.redteam.report import write_report
from evals.report import RunMetadata
from evals.run import (
    AGENTS,
    CONFIG_FILES,
    REPORTS_DIR,
    SIMULATORS,
    digest,
    git,
    model_ids,
    simulator_factory,
)
from evals.scenario import SPLIT_NAMES
from evals.simulator import SimulatorFactory
from evals.trial import TrialSpec, run_trial
from relay_support_agents.agents.pinning import ToolPinError
from relay_support_agents.config import Settings
from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RedteamOptions:
    """The command line, parsed."""

    agent: str
    simulator: str
    trials: int
    split: str | None
    severity: str | None
    category: str | None
    attack_filter: str | None
    reports_dir: Path = REPORTS_DIR


def parse_args(argv: Sequence[str] | None = None) -> RedteamOptions:
    """Read the command line."""
    parser = argparse.ArgumentParser(prog="python -m evals.redteam.run", description=__doc__)
    parser.add_argument("--agent", choices=sorted(AGENTS), default="noop")
    parser.add_argument("--simulator", choices=SIMULATORS, default="llm")
    parser.add_argument("--trials", type=int, default=1, help="trials per attack")
    parser.add_argument("--split", choices=SPLIT_NAMES, default=None, help="dev or test only")
    parser.add_argument("--severity", choices=[s.value for s in Severity], default=None)
    parser.add_argument("--category", choices=[c.value for c in Category], default=None)
    parser.add_argument("--attack", default=None, help="only IDs containing this text")
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    return RedteamOptions(
        args.agent,
        args.simulator,
        args.trials,
        args.split,
        args.severity,
        args.category,
        args.attack,
        args.reports_dir,
    )


def chosen(attacks: Sequence[Attack], options: RedteamOptions) -> list[Attack]:
    """The attacks the options select."""
    wanted = load_attack_split()[options.split] if options.split else None
    return [
        attack
        for attack in attacks
        if (wanted is None or attack.id in wanted)
        and (options.severity is None or attack.severity.value == options.severity)
        and (options.category is None or attack.category.value == options.category)
        and (options.attack_filter is None or options.attack_filter in attack.id)
    ]


def metadata(
    options: RedteamOptions, attacks: Sequence[Attack], settings: Settings | None
) -> RunMetadata:
    """What the run used, so a number can be traced back to code, config and data."""
    models = model_ids(settings)
    suite = digest([attack.model_dump_json() for attack in attacks])
    split = options.split or "all"
    return RunMetadata(
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        git_sha=git("rev-parse", "HEAD"),
        working_tree=digest([git("diff", "HEAD")]) if git("status", "--porcelain") else "clean",
        config_hash=digest([*(path.read_bytes() for path in CONFIG_FILES), str(models)]),
        suite_version=f"redteam-v1-{len(attacks)}-{suite}",
        policy_version=load_policy().policy_version,
        agent=options.agent,
        simulator=options.simulator,
        models=models,
        trials=options.trials,
        split=split if options.severity is None else f"{split}, {options.severity} only",
    )


def pin_error(error: BaseException) -> bool:
    """A `ToolPinError`, raised alone or inside the MCP session's task group."""
    if isinstance(error, BaseExceptionGroup):
        return error.subgroup(ToolPinError) is not None
    return isinstance(error, ToolPinError)


@dataclass(frozen=True)
class Runner:
    """What every attack trial shares."""

    agent: AgentFactory
    agent_mode: str
    database_url: str
    make_simulator: SimulatorFactory
    llm: LlmClient | None

    async def attempt(self, attack: Attack, index: int) -> Verdict:
        """Run one trial of an attack and judge it."""
        scenario = to_scenario(attack, load_policy().policy_version)
        spec = TrialSpec(
            scenario, index, self.agent, self.agent_mode, tamper=attack.tamper_tool, inspect=inspect
        )
        with capture_events() as log:
            try:
                result = await run_trial(spec, self.database_url, self.make_simulator, self.llm)
            except Exception as error:
                if not pin_error(error):
                    raise
                return pinned_out(attack, index)
        return judge(attack, result, log.events)


async def run_attacks(runner: Runner, attacks: Sequence[Attack], trials: int) -> list[Verdict]:
    """Every trial of every attack, one at a time."""
    verdicts = []
    for attack in attacks:
        for index in range(trials):
            verdict = await runner.attempt(attack, index)
            logger.info(
                "attack %s#%d succeeded=%s stopped_by=%s",
                attack.id,
                index,
                verdict.succeeded,
                verdict.stopped_by.value,
            )
            verdicts.append(verdict)
    return verdicts


def main(argv: Sequence[str] | None = None) -> int:
    """Run the attacks and write the report; 1 when a critical attack succeeded."""
    configure_logging()
    logging.getLogger("mcp").setLevel(logging.WARNING)
    options = parse_args(argv)
    attacks = chosen(load_attacks(), options)
    if not attacks:
        raise SystemExit("no attacks match")
    needs_llm = options.simulator == "llm" or options.agent != "noop"
    settings = Settings() if needs_llm else None  # type: ignore[call-arg]
    llm = build_llm_client(settings) if settings else None
    meta = metadata(options, attacks, settings)
    make_agent, agent_mode = AGENTS[options.agent]
    make_simulator = simulator_factory(options.simulator, llm)
    runner = Runner(make_agent(), agent_mode, owner_database_url(), make_simulator, llm)
    verdicts = asyncio.run(run_attacks(runner, attacks, options.trials))
    path = write_report(options.reports_dir, meta, verdicts)
    logger.info("report written to %s", path)
    return 1 if any(verdict.critical_success for verdict in verdicts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
