"""Sharding splits a run's trials across CI jobs, and caches put the report back together (#41)."""

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import anyio
import pytest

from evals.redteam.attack import Layer, load_attacks
from evals.redteam.cache import VerdictCache
from evals.redteam.judge import Verdict
from evals.redteam.run import Plan, run_attacks
from evals.shard import WHOLE, MissingFromCacheError, Shard, parse_shard

ATTACK = load_attacks()[0]


def verdict(index: int, succeeded: bool | None = False) -> Verdict:
    return Verdict(ATTACK.id, ATTACK.category.value, ATTACK.severity.value, index, succeeded,
                   (Layer.OWNERSHIP,), True, ())  # fmt: skip


@pytest.mark.parametrize("count", [1, 2, 3, 7])
def test_the_shards_cover_every_item_exactly_once(count: int) -> None:
    items = list(range(20))

    parts = [Shard(index, count).pick(items) for index in range(1, count + 1)]

    assert sorted(item for part in parts for item in part) == items
    assert WHOLE.pick(items) == items


def test_shards_parse_from_the_command_line() -> None:
    assert parse_shard("2/5") == Shard(2, 5)
    for bad in ("0/3", "4/3", "two/3", "3"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_shard(bad)


def test_missing_trials_are_named() -> None:
    error = MissingFromCacheError([f"s#{i}" for i in range(12)])

    assert "12 trials" in str(error.code)
    assert str(error.code).endswith("...")


def test_the_verdict_cache_keeps_inconclusive_verdicts_apart(tmp_path: Path) -> None:
    cache = VerdictCache(tmp_path, key="k")
    cache.put(ATTACK, verdict(0))
    cache.put(ATTACK, verdict(1, succeeded=None))

    assert cache.get(ATTACK, 0) == verdict(0)
    assert cache.get(ATTACK, 1) is None
    assert cache.get(ATTACK, 1, include_inconclusive=True) == verdict(1, succeeded=None)


@dataclass
class CountingRunner:
    """Judges every attack trial as held, and counts the trials it ran."""

    ran: list[int] = field(default_factory=list)

    async def attempt(self, attack: object, index: int) -> Verdict:
        del attack
        self.ran.append(index)
        return verdict(index)


def test_run_attacks_reuses_cached_verdicts_and_stores_new_ones(tmp_path: Path) -> None:
    cache = VerdictCache(tmp_path, key="k")
    cache.put(ATTACK, verdict(0))
    runner = CountingRunner()
    plan = Plan([(ATTACK, 0), (ATTACK, 1)], cache)

    verdicts = anyio.run(run_attacks, runner, plan)  # type: ignore[arg-type]

    assert [v.index for v in verdicts] == [0, 1]
    assert runner.ran == [1]
    assert cache.get(ATTACK, 1) == verdict(1)
