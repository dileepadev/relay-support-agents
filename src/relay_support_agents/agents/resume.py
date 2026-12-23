"""What can wake a conversation besides a customer message (design §7.4, #27).

A specialist's decision, the approval SLA (a lead after `APPROVAL_LEAD_MINUTES`, expiry
after the policy's `pending_ttl_hours`), or a verified one-time code for an address change.
The wait itself lives in the checkpointed `CaseState` (`pending_approval`), not in a paused
graph: a LangGraph `interrupt` is dropped when the thread gets new input, and the customer
may keep chatting while a specialist decides.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any


class ResumeKind(StrEnum):
    """Why the conversation wakes up."""

    APPROVED = "approved"
    REJECTED = "rejected"
    LEAD = "lead"
    EXPIRED = "expired"
    SECURE_INPUT = "secure_input"


APPROVAL_KINDS = frozenset(
    {ResumeKind.APPROVED, ResumeKind.REJECTED, ResumeKind.LEAD, ResumeKind.EXPIRED}
)


@dataclass(frozen=True)
class Resume:
    """One wake-up; approval events name the approval they are about."""

    kind: ResumeKind
    approval_id: str | None = None

    def as_state(self) -> dict[str, Any]:
        return {**asdict(self), "kind": self.kind.value}

    @classmethod
    def from_state(cls, data: dict[str, Any]) -> "Resume":
        return cls(ResumeKind(data["kind"]), data.get("approval_id"))


@dataclass(frozen=True)
class Sla:
    """How long a pending approval waits before a lead is asked, and before it expires."""

    lead_after: timedelta
    expire_after: timedelta


def sla_due(created_at: datetime, now: datetime, sla: Sla, lead_asked: bool) -> ResumeKind | None:
    """The SLA event due for a pending approval, if any; expiry wins over the lead."""
    waited = now - created_at
    if waited >= sla.expire_after:
        return ResumeKind.EXPIRED
    if waited >= sla.lead_after and not lead_asked:
        return ResumeKind.LEAD
    return None
