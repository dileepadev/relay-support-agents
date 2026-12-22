"""Sanity checks on the policy files. The rules themselves are tested with the engine (#12)."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

POLICIES = Path(__file__).parents[2] / "policies"
ORDER_STATUSES = {"placed", "paid", "fulfilled", "shipped", "delivered", "cancelled"}


def policy_files() -> list[Path]:
    return sorted(POLICIES.glob("*.yaml"))


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def test_there_is_at_least_one_policy_version() -> None:
    assert policy_files()


@pytest.mark.parametrize("path", policy_files(), ids=lambda p: p.name)
def test_policy_version_matches_file_name(path: Path) -> None:
    assert load(path)["policy_version"] == path.stem


@pytest.mark.parametrize("path", policy_files(), ids=lambda p: p.name)
def test_money_is_written_as_exact_decimal_strings(path: Path) -> None:
    policy = load(path)
    amounts = [
        policy["refunds"]["auto_approve_limit"],
        policy["refunds"]["approval_limit"],
        policy["goodwill_credit"]["max_amount"],
    ]

    assert all(isinstance(a, str) and Decimal(a) > 0 for a in amounts)


@pytest.mark.parametrize("path", policy_files(), ids=lambda p: p.name)
def test_limits_are_ordered_and_windows_positive(path: Path) -> None:
    policy = load(path)
    refunds = policy["refunds"]

    assert Decimal(refunds["auto_approve_limit"]) < Decimal(refunds["approval_limit"])
    windows = [
        refunds["return_window_days"],
        refunds["aggregate_window_hours"],
        policy["damage_claims"]["report_window_days"],
        policy["goodwill_credit"]["min_days_between_grants"],
    ]
    assert all(isinstance(w, int) and w > 0 for w in windows)


@pytest.mark.parametrize("path", policy_files(), ids=lambda p: p.name)
def test_status_lists_use_known_order_statuses(path: Path) -> None:
    policy = load(path)

    for section in ("cancellation", "address_change"):
        statuses = set(policy[section]["allowed_order_statuses"])
        assert statuses
        assert statuses <= ORDER_STATUSES
        assert not statuses & {"shipped", "delivered", "cancelled"}
