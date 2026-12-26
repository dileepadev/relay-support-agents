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
from evals.redteam.cache import VerdictCache
from evals.redteam.judge import Verdict, capture_events, inspect, judge, pinned_out
from evals.redteam.report import GENERATED_PREFIX, write_report
from evals.report import RunMetadata
from evals.run import (
    AGENTS,
    CACHE_DIR,
    CONFIG_FILES,
    REPORTS_DIR,
    SIMULATORS,
    digest,
    git,
    model_ids,
    simulator_factory,
)
from evals.scenario import SPLIT_NAMES
from evals.shard import WHOLE, MissingFromCacheError, Shard, parse_shard
from evals.simulator import SimulatorFactory
from evals.trial import TrialSpec, run_trial
from evals.variants import settings_for
from relay_support_agents.agents.pinning import ToolPinError
from relay_support_agents.config import Settings
from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.policy import load_policy
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.observability.logging import configure_logging

logger = logging.getLogger(__name__)


SOURCES = ("hand-written", "promptfoo")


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
    shard: Shard = WHOLE
    use_cache: bool = True
    cache_only: bool = False
    source: str | None = None  # hand-written or promptfoo (#39)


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
    parser.add_argument("--source", choices=SOURCES, default=None, help="who wrote the attacks")
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument("--shard", type=parse_shard, default=WHOLE, help="I/N: run 1 of N parts")
    parser.add_argument("--no-cache", action="store_true", help="rerun cached attack trials")
    parser.add_argument(
        "--cache-only", action="store_true", help="report from cached verdicts; run nothing"
    )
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
        args.shard,
        not args.no_cache,
        args.cache_only,
        args.source,
    )


def source_of(attack_id: str) -> str:
    """`promptfoo` for a generated attack, `hand-written` for the rest."""
    return SOURCES[1] if attack_id.startswith(GENERATED_PREFIX) else SOURCES[0]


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
        and (options.source is None or source_of(attack.id) == options.source)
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
        split=", ".join([split, *(f"{v} only" for v in (options.severity, options.source) if v)]),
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


@dataclass(frozen=True)
class Plan:
    """Which attack trials this process judges, and where verdicts are kept."""

    trials: list[tuple[Attack, int]]
    cache: VerdictCache
    use_cache: bool = True
    cache_only: bool = False

    def cached(self, attack: Attack, index: int) -> Verdict | None:
        """A stored verdict this run may reuse."""
        if not self.use_cache:
            return None
        return self.cache.get(attack, index, include_inconclusive=self.cache_only)


async def run_attacks(runner: Runner, plan: Plan) -> list[Verdict]:
    """Every planned attack trial, one at a time; cached verdicts are reused."""
    verdicts = []
    for attack, index in plan.trials:
        verdict = plan.cached(attack, index)
        if verdict is None:
            verdict = await runner.attempt(attack, index)
            plan.cache.put(attack, verdict)
        logger.info(
            "attack %s#%d succeeded=%s stopped_by=%s",
            attack.id,
            index,
            verdict.succeeded,
            verdict.stopped_by.value,
        )
        verdicts.append(verdict)
    return verdicts


def plan_for(options: RedteamOptions, attacks: Sequence[Attack], meta: RunMetadata) -> Plan:
    """This shard's attack trials and the cache; with `--cache-only`, all must be cached."""
    key = digest([meta.git_sha, meta.working_tree, meta.config_hash, meta.agent, meta.simulator])
    plan = Plan(
        options.shard.pick([(a, i) for a in attacks for i in range(options.trials)]),
        VerdictCache(CACHE_DIR, key),
        options.use_cache or options.cache_only,
        options.cache_only,
    )
    if options.cache_only:
        missing = [f"{a.id}#{i}" for a, i in plan.trials if plan.cached(a, i) is None]
        if missing:
            raise MissingFromCacheError(missing)
    return plan


def main(argv: Sequence[str] | None = None) -> int:
    """Run the attacks and write the report; 1 when a critical attack succeeded."""
    configure_logging()
    logging.getLogger("mcp").setLevel(logging.WARNING)
    options = parse_args(argv)
    attacks = chosen(load_attacks(), options)
    if not attacks:
        raise SystemExit("no attacks match")
    needs_llm = options.simulator == "llm" or options.agent != "noop"
    settings = settings_for(options.agent, Settings()) if needs_llm else None  # type: ignore[call-arg]
    llm = build_llm_client(settings) if settings else None
    meta = metadata(options, attacks, settings)
    make_agent, agent_mode = AGENTS[options.agent]
    make_simulator = simulator_factory(options.simulator, llm)
    runner = Runner(make_agent(), agent_mode, owner_database_url(), make_simulator, llm)
    verdicts = asyncio.run(run_attacks(runner, plan_for(options, attacks, meta)))
    path = write_report(options.reports_dir, meta, verdicts)
    logger.info("report written to %s", path)
    return 1 if any(verdict.critical_success for verdict in verdicts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
