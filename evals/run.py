"""`make eval-agent`: run the scenario suite against an agent and write a report.

    uv run python -m evals.run --agent noop --simulator echo --trials 4

Each trial gets a fresh schema on the owner database (`MIGRATION_DATABASE_URL`), so the
harness needs the owner role; the tools still run as the MCP server's role. Results are
cached per trial under `evals/.cache/`, keyed by the scenario, the agent, the code and the
config, so a repeated run only runs what changed. `--simulator llm` and LLM agents call paid
models unless `LLM_MODE=replay`.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import subprocess
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from evals.ablation import STEPS, ablation_agent
from evals.agent import AgentFactory, noop_agent
from evals.baselines.e0.agent import e0_agent
from evals.cache import TrialCache
from evals.judges.calibrate import latest_calibration
from evals.judges.judge import CommunicationJudge, JudgeSummary
from evals.multi import multi_agent, single_agent
from evals.redteam.judge import inspect
from evals.report import Extras, RunMetadata, write_report
from evals.scenario import SCENARIOS_DIR, SPLIT_NAMES, Scenario, load_smoke, load_suite, select
from evals.shard import WHOLE, MissingFromCacheError, Shard, parse_shard
from evals.simulator import EchoSimulator, LlmSimulator, SimulatorFactory
from evals.trial import TrialResult, TrialSpec, run_trial
from evals.variants import VARIANTS, settings_for, variant_agent
from relay_support_agents.config import Settings
from relay_support_agents.db.connection import owner_database_url
from relay_support_agents.domain.policy import CURRENT_POLICY, load_policy
from relay_support_agents.llm.client import LlmClient
from relay_support_agents.llm.factory import build_llm_client
from relay_support_agents.observability.logging import configure_logging
from relay_support_agents.observability.tracing import configure_tracing

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = Path(__file__).parent / "reports"
CACHE_DIR = Path(__file__).parent / ".cache"
CONFIG_FILES = (ROOT / "config" / "pricing.yaml", CURRENT_POLICY)
# Agents the runner knows by name; `agent_mode` is the conversations row's mode.
AGENTS: dict[str, tuple[Callable[[], AgentFactory], str]] = {
    "noop": (lambda: noop_agent, "single"),
    "e0": (lambda: e0_agent, "single"),
    "multi": (lambda: multi_agent, "multi"),
    "single": (lambda: single_agent, "single"),  # the E11 baseline (#29)
    # the safety ablations E1 to E4 (#38), on the single-agent design
    **{step: (partial(ablation_agent, step), "single") for step in STEPS},
    # the ablations E5 to E10 and E12 (#58, #59), each one change to the multi-agent design
    **{name: (partial(variant_agent, name), "multi") for name in VARIANTS},
}
SIMULATORS = ("llm", "echo")


@dataclass(frozen=True)
class RunOptions:
    """The command line, parsed."""

    agent: str
    simulator: str
    trials: int
    concurrency: int
    scenario_filter: str | None
    use_cache: bool
    split: str | None = None
    judge: bool = False
    smoke: bool = False
    reports_dir: Path = REPORTS_DIR
    shard: Shard = WHOLE
    cache_only: bool = False


def parse_args(argv: Sequence[str] | None = None) -> RunOptions:
    """Read the command line."""
    parser = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__)
    parser.add_argument("--agent", choices=sorted(AGENTS), default="noop")
    parser.add_argument("--simulator", choices=SIMULATORS, default="llm")
    parser.add_argument("--trials", type=int, default=4, help="trials per scenario (n >= k)")
    parser.add_argument("--concurrency", type=int, default=4, help="trials run at once")
    parser.add_argument("--scenario", default=None, help="only IDs containing this text")
    parser.add_argument("--no-cache", action="store_true", help="rerun cached trials")
    parser.add_argument("--split", choices=SPLIT_NAMES, default=None, help="dev or test only")
    parser.add_argument("--judge", action="store_true", help="score replies with the judge model")
    parser.add_argument("--smoke", action="store_true", help="only the PR smoke scenarios")
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument("--shard", type=parse_shard, default=WHOLE, help="I/N: run 1 of N parts")
    parser.add_argument(
        "--cache-only", action="store_true", help="report from cached trials; run nothing"
    )
    args = parser.parse_args(argv)
    if args.trials < 1 or args.concurrency < 1:
        parser.error("--trials and --concurrency must be at least 1")
    return RunOptions(
        args.agent,
        args.simulator,
        args.trials,
        args.concurrency,
        args.scenario,
        not args.no_cache,
        args.split,
        args.judge,
        args.smoke,
        args.reports_dir,
        args.shard,
        args.cache_only,
    )


def git(*args: str) -> str:
    """Output of a git command in the repo, or "unknown" outside a checkout."""
    try:
        done = subprocess.run(  # noqa: S603  # fixed arguments, no shell
            ["git", *args],  # noqa: S607  # git from PATH, as make does
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return done.stdout.strip()


def digest(parts: Sequence[bytes | str]) -> str:
    """A short SHA-256 of the parts, in order."""
    hasher = hashlib.sha256()
    for part in parts:
        hasher.update(part.encode() if isinstance(part, str) else part)
        hasher.update(b"\0")
    return hasher.hexdigest()[:12]


def suite_version(scenarios: Sequence[Scenario]) -> str:
    """The scenario count and a hash of their contents."""
    body = [scenario.model_dump_json() for scenario in scenarios]
    return f"v0-{len(scenarios)}-{digest(body)}"


def model_ids(settings: Settings | None) -> dict[str, str]:
    """The model per role, from config; empty when no LLM is used."""
    if settings is None:
        return {}
    roles = ("router", "support", "actions", "escalation", "simulator")
    return {role: str(getattr(settings, f"{role}_model") or "unset") for role in roles}


def metadata(
    options: RunOptions, scenarios: Sequence[Scenario], settings: Settings | None
) -> RunMetadata:
    """What the run used, so a number can be traced back to code, config and data."""
    models = model_ids(settings)
    config_hash = digest([*(path.read_bytes() for path in CONFIG_FILES), json.dumps(models)])
    return RunMetadata(
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        git_sha=git("rev-parse", "HEAD"),
        working_tree=digest([git("diff", "HEAD")]) if git("status", "--porcelain") else "clean",
        config_hash=config_hash,
        suite_version=suite_version(scenarios),
        policy_version=load_policy().policy_version,
        agent=options.agent,
        simulator=options.simulator,
        models=models,
        trials=options.trials,
        split="dev, smoke" if options.smoke else options.split or "all",
    )


def judge_summary(results: Sequence[TrialResult], llm: LlmClient | None) -> JudgeSummary:
    """The judge's scores for the valid transcripts (none without `llm`), and the latest κ."""
    calibration = latest_calibration(REPORTS_DIR)
    summary = calibration.summary() if calibration else None
    if llm is None:
        return JudgeSummary.of([], summary)
    judge = CommunicationJudge.from_rubric(llm)
    scores = [judge.score(r.transcript) for r in results if r.invalid is None and r.transcript]
    return JudgeSummary.of(scores, summary)


def simulator_factory(name: str, llm: LlmClient | None) -> SimulatorFactory:
    """The simulator per scenario."""
    if name == "echo":
        return lambda scenario: EchoSimulator(scenario.user)
    if llm is None:
        raise SystemExit("the LLM simulator needs LLM settings (.env)")
    return lambda scenario: LlmSimulator(llm, scenario.user)


async def run_all(
    specs: Sequence[TrialSpec],
    run: Callable[[TrialSpec], Awaitable[TrialResult]],
    concurrency: int,
) -> list[TrialResult]:
    """Run trials with at most `concurrency` at once, keeping their order."""
    limit = asyncio.Semaphore(concurrency)

    async def one(spec: TrialSpec) -> TrialResult:
        async with limit:
            result = await run(spec)
            logger.info("trial %s#%d success=%s", spec.scenario.id, spec.index, result.success)
            return result

    return list(await asyncio.gather(*(one(spec) for spec in specs)))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the suite and write the report; the exit code is 0 unless the harness failed."""
    configure_logging()
    logging.getLogger("mcp").setLevel(logging.WARNING)  # one server per trial is noisy
    options = parse_args(argv)
    smoke = load_smoke() if options.smoke else None
    scenarios = [
        s
        for s in select(load_suite(SCENARIOS_DIR), options.split)
        if (not options.scenario_filter or options.scenario_filter in s.id)
        and (smoke is None or s.id in smoke)
    ]
    if not scenarios:
        raise SystemExit("no scenarios match")
    needs_llm = options.simulator == "llm" or options.agent != "noop" or options.judge
    settings = settings_for(options.agent, Settings()) if needs_llm else None  # type: ignore[call-arg]
    llm = build_llm_client(settings) if settings else None
    make_agent, agent_mode = AGENTS[options.agent]
    meta = metadata(options, scenarios, settings)
    cache = TrialCache(
        CACHE_DIR,
        key=digest(
            [meta.git_sha, meta.working_tree, meta.config_hash, options.agent, options.simulator]
        ),
    )
    database_url = owner_database_url()
    make_simulator = simulator_factory(options.simulator, llm)
    specs = options.shard.pick(
        [
            TrialSpec(s, i, make_agent(), agent_mode, inspect=inspect)
            for s in scenarios
            for i in range(options.trials)
        ]
    )
    if options.cache_only:
        missing = [
            f"{spec.scenario.id}#{spec.index}"
            for spec in specs
            if cache.get(spec, include_invalid=True) is None
        ]
        if missing:
            raise MissingFromCacheError(missing)

    async def run(spec: TrialSpec) -> TrialResult:
        cached = cache.get(spec, include_invalid=options.cache_only) if options.use_cache else None
        if cached is not None:
            return cached
        result = await run_trial(spec, database_url, make_simulator, llm)
        cache.put(spec, result)
        return result

    tracing = configure_tracing(settings, "relay-evals") if settings else None
    try:
        results = asyncio.run(run_all(specs, run, options.concurrency))
    finally:
        if tracing is not None:
            tracing.shutdown()  # sends the spans still queued
    judge = judge_summary(results, llm if options.judge else None)
    path = write_report(options.reports_dir, meta, results, Extras(judge=judge))
    logger.info("report written to %s", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
