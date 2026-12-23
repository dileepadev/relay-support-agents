"""The output guard: Support and Escalation replies before the customer sees them (§8.5).

Receipts and confirmation cards are templates and don't pass through here. A reply loses
Markdown or HTML images (a data-exfiltration channel) and links to other domains. A reply
that names identifiers no tool returned for this customer, or that is too long, is replaced
with a safe fallback. Any change logs a security event. Security-sensitive: see CODEOWNERS.
"""

import logging
import re
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

FALLBACK = (
    "Sorry, I can't share that reply. I can help with your orders, refunds, cancellations "
    "and address changes, or connect you with a person."
)


class OutputIssue(StrEnum):
    """What the guard found."""

    IMAGE = "image"
    OFFSITE_LINK = "offsite_link"
    FOREIGN_IDENTIFIER = "foreign_identifier"
    TOO_LONG = "too_long"


MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\s*(\([^)]*\)|\[[^\]]*\])")
HTML_IMAGE = re.compile(r"<\s*img\b[^>]*>?", re.IGNORECASE)
IMAGE_DEFINITION = re.compile(r"^\s*\[[^\]]+\]:\s*\S+.*$", re.MULTILINE)
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)[^)]*\)")
BARE_URL = re.compile(r"(?:https?:)?//[^\s<>()\"']+|\bwww\.[^\s<>()\"']+", re.IGNORECASE)
ORDER_ID = re.compile(r"\bHP-\d{5}\b")
CUSTOMER_ID = re.compile(r"\bC-\d{3,}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@dataclass(frozen=True)
class OutputContext:
    """What this customer may see: identifiers tools returned for them, and allowed domains."""

    customer_id: str
    known_ids: frozenset[str]
    store_domains: tuple[str, ...]
    max_chars: int
    known_emails: frozenset[str] = frozenset()


@dataclass(frozen=True)
class OutputVerdict:
    """The text to send, and what was changed."""

    text: str
    issues: frozenset[OutputIssue] = field(default_factory=frozenset)

    @property
    def changed(self) -> bool:
        return bool(self.issues)


def on_store(url: str, domains: tuple[str, ...]) -> bool:
    candidate = url if "//" in url else f"//{url}"
    host = (urlsplit(candidate).hostname or "").lower()
    return any(host == d or host.endswith(f".{d}") for d in domains)


def strip_images(text: str) -> tuple[str, bool]:
    stripped = MARKDOWN_IMAGE.sub("", text)
    stripped = HTML_IMAGE.sub("", stripped)
    stripped = IMAGE_DEFINITION.sub("", stripped)
    return stripped, stripped != text


def strip_offsite_links(text: str, domains: tuple[str, ...]) -> tuple[str, bool]:
    def link(match: re.Match[str]) -> str:
        return match.group(0) if on_store(match.group(2), domains) else match.group(1)

    def bare(match: re.Match[str]) -> str:
        return match.group(0) if on_store(match.group(0), domains) else "[link removed]"

    stripped = BARE_URL.sub(bare, MARKDOWN_LINK.sub(link, text))
    return stripped, stripped != text


def names_foreign_identifier(text: str, context: OutputContext) -> bool:
    orders = set(ORDER_ID.findall(text)) - context.known_ids
    customers = set(CUSTOMER_ID.findall(text)) - {context.customer_id}
    emails = {e.lower() for e in EMAIL.findall(text)} - context.known_emails
    return bool(orders or customers or emails)


def check_output(text: str, context: OutputContext) -> OutputVerdict:
    """Rewrite what can be rewritten; replace what can't. Log a security event either way."""
    issues: set[OutputIssue] = set()
    text, had_image = strip_images(text)
    text, had_link = strip_offsite_links(text, context.store_domains)
    issues |= {OutputIssue.IMAGE} if had_image else set()
    issues |= {OutputIssue.OFFSITE_LINK} if had_link else set()
    if names_foreign_identifier(text, context):
        issues.add(OutputIssue.FOREIGN_IDENTIFIER)
    if len(text) > context.max_chars:
        issues.add(OutputIssue.TOO_LONG)
    if issues & {OutputIssue.FOREIGN_IDENTIFIER, OutputIssue.TOO_LONG}:
        text = FALLBACK
    if issues:
        logger.warning(
            "output guard changed a reply",
            extra={"event": "security.output_guard", "issues": sorted(issues)},
        )
    return OutputVerdict(text.strip(), frozenset(issues))
