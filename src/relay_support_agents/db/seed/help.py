"""Load the help-center articles and fill in the numbers from the policy file.

The article text lives in `help_articles.yaml`, written from policies/POLICY.md. Every number
in it is a placeholder filled from the `PolicyConfig` the seed uses, so the help center and
the policy engine always state the same limits.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.domain.policy import PolicyConfig

HELP_ARTICLES = Path(__file__).parent / "help_articles.yaml"


class HelpArticle(BaseModel):
    """One article as written in the YAML, before its placeholders are filled."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^HA-\d+$")
    slug: str = Field(pattern=r"^[a-z0-9-]+$")
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)


class HelpCenter(BaseModel):
    """The whole file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    articles: tuple[HelpArticle, ...] = Field(min_length=1)


def policy_values(policy: PolicyConfig) -> dict[str, str]:
    """The placeholder values, from the policy file."""
    currency = "$" if policy.currency == "USD" else f"{policy.currency} "
    return {
        "return_window_days": str(policy.refunds.return_window_days),
        "auto_approve_limit": f"{currency}{policy.refunds.auto_approve_limit}",
        "approval_limit": f"{currency}{policy.refunds.approval_limit}",
        "report_window_days": str(policy.damage_claims.report_window_days),
        "goodwill_max": f"{currency}{policy.goodwill_credit.max_amount}",
        "goodwill_days": str(policy.goodwill_credit.min_days_between_grants),
    }


def help_article_rows(
    policy: PolicyConfig, now: datetime, path: Path = HELP_ARTICLES
) -> list[dict[str, Any]]:
    """`help_articles` rows for `policy`, with every placeholder filled."""
    center = HelpCenter.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    values = policy_values(policy)
    return [
        {
            "id": article.id,
            "slug": article.slug,
            "title": article.title,
            "body": article.body.strip().format(**values),
            "policy_version": policy.policy_version,
            "updated_at": now,
        }
        for article in center.articles
    ]
