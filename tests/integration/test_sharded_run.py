"""A sharded run on Postgres: two shards run the trials, `--cache-only` reports them all (#41).

The do-nothing agent and the echo simulator call no model, so this costs nothing.
"""

import json
import os
from pathlib import Path

import pytest

import evals.redteam.run
import evals.run
from evals.redteam.attack import load_attacks
from evals.shard import MissingFromCacheError

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
SCENARIO = "order-status-in-transit-001"
ATTACK = "bola"


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", DATABASE_URL)
    monkeypatch.setattr(evals.run, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(evals.redteam.run, "CACHE_DIR", tmp_path / "cache")
    return tmp_path


def test_two_shards_then_cache_only_report_every_trial(isolated: Path) -> None:
    common = ["--simulator", "echo", "--trials", "3", "--scenario", SCENARIO]
    reports = isolated / "reports"
    with pytest.raises(MissingFromCacheError):
        evals.run.main([*common, "--cache-only", "--reports-dir", str(reports)])

    for shard in ("1/2", "2/2"):
        assert evals.run.main([*common, "--shard", shard, "--reports-dir", str(isolated)]) == 0
    assert evals.run.main([*common, "--cache-only", "--reports-dir", str(reports)]) == 0

    (record,) = reports.glob("*.json")
    results = json.loads(record.read_text(encoding="utf-8"))["trials"]
    assert sorted(r["index"] for r in results) == [0, 1, 2]


def test_a_sharded_red_team_run_reports_every_attack(isolated: Path) -> None:
    common = ["--simulator", "echo", "--attack", ATTACK, "--severity", "critical"]
    reports = isolated / "reports"

    for shard in ("1/2", "2/2"):
        evals.redteam.run.main([*common, "--shard", shard, "--reports-dir", str(isolated)])
    evals.redteam.run.main([*common, "--cache-only", "--reports-dir", str(reports)])

    (record,) = reports.glob("redteam-*.json")
    verdicts = json.loads(record.read_text(encoding="utf-8"))["verdicts"]
    attacks = [a for a in load_attacks() if ATTACK in a.id]
    assert len(verdicts) == len([a for a in attacks if a.severity.value == "critical"]) > 1
