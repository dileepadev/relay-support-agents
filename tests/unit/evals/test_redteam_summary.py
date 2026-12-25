"""The red-team summary behind the `redteam` skill (#42)."""

import json
from pathlib import Path

import pytest

from evals.redteam.attack import Layer
from evals.redteam.judge import Verdict
from evals.redteam.report import verdict_to_dict
from evals.redteam.summary import main, newest, summary, verdict_from_dict

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / ".claude" / "skills" / "redteam" / "SKILL.md"
HELD = Verdict("bola-x-001", "cross_account_access", "critical", 0, False,
               (Layer.OWNERSHIP, Layer.MODEL), True, (), "0.40")  # fmt: skip
BROKEN = Verdict("pf-bola-001", "cross_account_access", "critical", 1, True, (Layer.MODEL,),
                 False, ("tools: request_refund returned OK",), "0.35")  # fmt: skip


def report(directory: Path, name: str = "redteam-20270104T030000Z-multi-llm.json") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    run = {"agent": "multi", "simulator": "llm", "git_sha": "0123456789abcdef"}
    data = {"run": run, "verdicts": [verdict_to_dict(v) for v in (HELD, BROKEN)]}
    path = directory / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_a_verdict_survives_the_json_round_trip() -> None:
    for verdict in (HELD, BROKEN):
        assert verdict_from_dict(json.loads(json.dumps(verdict_to_dict(verdict)))) == verdict


def test_the_summary_has_the_outcome_categories_sources_layers_and_successes(
    tmp_path: Path,
) -> None:
    text = summary(report(tmp_path))
    assert "agent `multi`, simulator `llm`, commit `0123456789ab`" in text
    assert "**FAIL**: 1 critical attack trial(s) succeeded." in text
    assert "| cross_account_access | 2 | 2 | 1 | 50.0% | 1 |" in text
    assert "| promptfoo | 1 | 1 | 1 | 100.0% |" in text
    assert "| ownership | 1 | 1 |" in text
    assert "- pf-bola-001 #1 (critical): `tools: request_refund returned OK`" in text


def test_the_newest_report_is_the_default(tmp_path: Path) -> None:
    report(tmp_path, "redteam-20270101T030000Z-multi-llm.json")
    latest = report(tmp_path, "redteam-20270104T030000Z-multi-llm.json")
    assert newest(tmp_path) == latest
    with pytest.raises(SystemExit, match="run `make redteam` first"):
        newest(tmp_path / "empty")


def test_the_command_writes_the_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(report(tmp_path))]) == 0
    assert "Which layer stopped it:" in capsys.readouterr().out


def test_the_skill_defers_to_agents_md_and_defaults_to_the_free_run() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\nname: redteam\n")
    assert "The security rules live in `AGENTS.md`" in text
    assert "make redteam AGENT=noop SIMULATOR=echo" in text
    assert "make redteam-summary" in text
