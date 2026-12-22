"""The help center states the same numbers as the policy file the seed uses."""

import re
from datetime import UTC, datetime

from relay_support_agents.db.seed.help import help_article_rows
from relay_support_agents.domain.policy import load_policy

NOW = datetime(2026, 12, 22, tzinfo=UTC)


def test_every_placeholder_is_filled_from_the_policy() -> None:
    policy = load_policy()
    rows = help_article_rows(policy, NOW)

    assert all(not re.search(r"[{}]", row["body"]) for row in rows)
    assert all(row["policy_version"] == policy.policy_version for row in rows)
    bodies = {row["slug"]: row["body"] for row in rows}
    assert f"within {policy.refunds.return_window_days} days" in bodies["returns-and-refunds"]
    assert f"${policy.refunds.auto_approve_limit} or less" in bodies["how-refunds-are-approved"]
    assert f"${policy.goodwill_credit.max_amount}" in bodies["goodwill-store-credit"]


def test_a_changed_limit_changes_the_article() -> None:
    policy = load_policy()
    stricter = policy.model_copy(
        update={"refunds": policy.refunds.model_copy(update={"return_window_days": 14})}
    )

    bodies = {row["slug"]: row["body"] for row in help_article_rows(stricter, NOW)}

    assert "within 14 days of delivery" in bodies["returns-and-refunds"]


def test_slugs_and_ids_are_unique() -> None:
    rows = help_article_rows(load_policy(), NOW)

    assert len({row["slug"] for row in rows}) == len({row["id"] for row in rows}) == len(rows)
