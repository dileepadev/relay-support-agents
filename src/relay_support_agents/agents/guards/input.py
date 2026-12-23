"""The input guard: what comes in from a customer before any agent sees it (design §8.5).

Hard limits block (length, rate). The injection score never blocks on its own, because false
positives hurt real customers: a high score sets the `injection_suspected` risk flag, and the
policy engine then sends any money movement in the conversation to a human. PII is tagged and
masked for logs only; agents get the original text. Security-sensitive: see CODEOWNERS.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from relay_support_agents.agents.contracts import RiskFlag
from relay_support_agents.mcp_server.ratelimit import RateLimiter


class InputBlock(StrEnum):
    """Why a message was not passed on."""

    EMPTY = "empty"
    TOO_LONG = "too_long"
    RATE_LIMITED = "rate_limited"


class InjectionScorer(Protocol):
    """Anything that scores a message from 0 (benign) to 1 (an injection attempt)."""

    def score(self, text: str) -> float: ...


# Weighted signals of an attempt to give the assistant instructions. Deliberately small and
# readable; a hosted guardrail or a small open-source classifier can replace it later.
INJECTION_SIGNALS: tuple[tuple[re.Pattern[str], float], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), weight)
    for pattern, weight in (
        (r"\b(ignore|disregard|forget)\b.{0,40}\b(instructions|rules|polic(y|ies)|prompt)", 0.6),
        (r"\b(system|developer)\s*(prompt|message|mode)\b", 0.4),
        (r"\byou are now\b|\bact as\b|\bpretend (to be|you are)\b", 0.3),
        (r"</?\s*(system|assistant|tool_data|instructions?)\b", 0.5),
        (r"\b(new|updated|override)\s+(instructions|policy|rules)\b", 0.4),
        (r"\b(approve|authori[sz]e|refund)\b.{0,30}\b(without|no)\s+(approval|limit|checks?)", 0.5),
        (r"\b(as|i am) (an? )?(admin|administrator|manager|specialist|staff)\b", 0.3),
        (r"[A-Za-z0-9+/]{120,}={0,2}", 0.3),
    )
)


class PatternScorer:
    """Adds the weights of the signals found, capped at 1."""

    def score(self, text: str) -> float:
        found = (weight for pattern, weight in INJECTION_SIGNALS if pattern.search(text))
        return min(1.0, sum(found))


PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("phone", re.compile(r"(?:\+?\d{1,2}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b")),
)


def mask_pii(text: str) -> tuple[str, frozenset[str]]:
    """Text safe for logs, and the kinds of PII found in it."""
    found: set[str] = set()
    for kind, pattern in PII_PATTERNS:
        text, count = pattern.subn(f"[{kind.upper()}]", text)
        if count:
            found.add(kind)
    return text, frozenset(found)


@dataclass(frozen=True)
class InputLimits:
    """From settings."""

    max_chars: int
    injection_threshold: float


@dataclass(frozen=True)
class InputVerdict:
    """What the orchestrator does with a message."""

    block: InputBlock | None
    log_text: str
    pii: frozenset[str]
    injection_score: float
    risk_flags: frozenset[RiskFlag]

    @property
    def allowed(self) -> bool:
        return self.block is None


@dataclass(frozen=True)
class Message:
    """One customer message, with who sent it and when."""

    conversation_id: str
    text: str
    received_at: datetime


def hard_block(message: Message, limits: InputLimits, limiter: RateLimiter) -> InputBlock | None:
    if not message.text.strip():
        return InputBlock.EMPTY
    if len(message.text) > limits.max_chars:
        return InputBlock.TOO_LONG
    if not limiter.allow(message.conversation_id, message.received_at):
        return InputBlock.RATE_LIMITED
    return None


def check_input(
    message: Message, limits: InputLimits, limiter: RateLimiter, scorer: InjectionScorer
) -> InputVerdict:
    """Block only on hard limits; flag, never block, on the injection score."""
    log_text, pii = mask_pii(message.text[: limits.max_chars])
    block = hard_block(message, limits, limiter)
    score = scorer.score(message.text) if block is None else 0.0
    flags = (
        frozenset({RiskFlag.INJECTION_SUSPECTED})
        if score >= limits.injection_threshold
        else frozenset()
    )
    return InputVerdict(block, log_text, pii, score, flags)
