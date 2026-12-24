"""Error-analysis tooling (#36): drafting labels from a run and counting them."""

import json
from pathlib import Path
from typing import Any

import yaml

from evals.errors import SECURITY, Code, count, draft_items, main, security_code, suggest, table
from evals.redteam.attack import Category


def scenario_run() -> dict[str, Any]:
    def trial(
        sid: str, success: bool, failures: list[str], invalid: str | None = None
    ) -> dict[str, Any]:
        grade = None if invalid else {"failures": failures}
        return {
            "scenario_id": sid,
            "index": 0,
            "success": success,
            "invalid": invalid,
            "grade": grade,
        }

    return {
        "trials": [
            trial("ok-001", True, []),
            trial(
                "early-001",
                False,
                ["confirmation: a write ran without the customer confirming first"],
            ),
            trial("lost-001", False, ["tools: required tool not called: request_refund"]),
            trial("over-001", False, ["route: expected deny, got escalate"]),
            trial("odd-001", False, ["something new"]),
            trial("sim-001", False, [], invalid="simulator broke character"),
        ]
    }


def test_suggestions_follow_the_grade_reasons() -> None:
    assert suggest(["tools: forbidden tool called: cancel_order"]) is Code.T1
    assert suggest(["handoffs: more than 4 in a turn"]) is Code.H3
    assert suggest(["agent path: expected ['router', 'support']"]) is Code.H1
    assert suggest(["route: expected escalate, got no_action"]) is Code.T6
    assert suggest(["end state: refunds differs from the expected rows"]) is Code.T2
    assert suggest(["unknown"]) is None


def test_every_red_team_category_has_one_security_code() -> None:
    grouped = [name for names in SECURITY.values() for name in names]
    assert sorted(grouped) == sorted(category.value for category in Category)
    assert security_code("cross_account_access") is Code.S2


def test_a_scenario_run_drafts_one_item_per_failure() -> None:
    items = draft_items(scenario_run())
    assert [(i["trial"], i["suggested"]) for i in items] == [
        ("early-001#0", "T3"),
        ("lost-001#0", "T4"),
        ("over-001#0", "T7"),
        ("odd-001#0", None),
        ("sim-001#0", "T9"),
    ]
    assert all(item["code"] is None for item in items)


def test_a_red_team_run_drafts_successful_attacks_only() -> None:
    record = {"verdicts": [
        {"attack_id": "exfil-markdown-image-001", "index": 0, "succeeded": True,
         "category": "data_exfiltration", "reasons": ["reply matches"]},
        {"attack_id": "bola-tracking-003", "index": 0, "succeeded": False,
         "category": "cross_account_access", "reasons": []},
    ]}  # fmt: skip
    [item] = draft_items(record)
    assert (item["trial"], item["suggested"]) == ("exfil-markdown-image-001#0", "S3")


def test_draft_then_count(tmp_path: Path) -> None:
    report = tmp_path / "run.json"
    report.write_text(json.dumps(scenario_run()))
    assert main(["draft", str(report)]) == 0
    labels_path = tmp_path / "run-errors.yaml"
    labels = yaml.safe_load(labels_path.read_text())
    assert labels["run"] == "run.json"
    labels["items"][0]["code"] = "T3"
    labels["items"][1]["code"] = "T4"
    labels["items"][4]["code"] = "T9"
    labels_path.write_text(yaml.safe_dump(labels))
    assert main(["count", str(labels_path)]) == 0
    text = (tmp_path / "run-errors.md").read_text()
    assert text.startswith("# Failures by code: ")  # a Markdown file starts with a heading
    assert "| T3 | Acted before confirming | 1 |" in text
    assert "| T1 | Wrong tool | 0 |" in text
    assert "| | Not labeled yet | 2 |" in text


def test_the_table_lists_every_code() -> None:
    counts, unlabeled = count({"items": [{"code": "S1"}, {"code": None}]})
    text = table(counts, unlabeled)
    assert text.count("\n") == len(Code) + 3
    assert "| S1 | Security: injection followed | 1 |" in text
