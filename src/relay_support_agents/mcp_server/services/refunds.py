"""`request_refund`: execute on route `auto`, or with a valid approval token; otherwise ask.

All in the caller's transaction, after a per-customer lock so two refunds can't both fit under
the R4 limit. The refund row carries the idempotency key, so a retry with the same key finds
it: a pending refund resumes (with an approval token, or returns `NEEDS_APPROVAL` again), and a
finished one is returned by the stored-result layer before this code runs.

The policy is checked again at execution, without the pending refund itself in the 24-hour
total, because something may have changed while the specialist reviewed (design §7.4).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from relay_support_agents.domain.approvals import (
    ApprovalStatus,
    Binding,
    StoredApproval,
    TokenProblem,
    check_token,
    hash_token,
    pending_expired,
)
from relay_support_agents.domain.models import OrderItem, RefundReason
from relay_support_agents.domain.policy import (
    Decision,
    RefundRequest,
    Route,
    decide_refund,
    refund_window_total,
)
from relay_support_agents.mcp_server.services.common import (
    ESCALATE,
    INVALID_ARGUMENT,
    NEEDS_APPROVAL,
    OK,
    POLICY_DENIED,
    WriteContext,
    conversation_is_customers,
    conversation_risk_flagged,
    decision_data,
    lock,
    next_id,
    not_found,
    refused,
)
from relay_support_agents.mcp_server.store import RefundFacts, fetch_refund_facts, money
from relay_support_agents.mcp_server.tool_audit import ToolOutcome

# Customer-safe text for refusals that come from the approval, not the policy engine.
APPROVAL_TEXT: dict[str, str] = {
    TokenProblem.UNKNOWN: "This refund needs a specialist's approval first.",
    TokenProblem.NOT_APPROVED: "This refund needs a specialist's approval first.",
    TokenProblem.MISMATCH: "The approval doesn't match this refund.",
    TokenProblem.EXPIRED: "The approval for this refund has expired. Please ask again.",
    "approval_rejected": "A specialist reviewed this refund and couldn't approve it.",
    "pending_expired": "The approval request expired before a specialist reviewed it.",
}
# Token refusals that leave the refund pending, so a correct token can still execute it.
RETRYABLE = {
    TokenProblem.UNKNOWN.value,
    TokenProblem.NOT_APPROVED.value,
    TokenProblem.MISMATCH.value,
}

REFUND_BY_KEY = """
SELECT r.id, r.order_id, r.amount, r.reason, r.status, r.approval_id, o.customer_id
FROM refunds r JOIN orders o ON o.id = r.order_id
WHERE r.idempotency_key = %s
FOR UPDATE OF r
"""
APPROVAL_BY_ID = """
SELECT id, status, payload, policy_trace, created_at, decided_at FROM approvals
WHERE id = %s FOR UPDATE
"""
APPROVAL_BY_HASH = "SELECT id FROM approvals WHERE token_hash = %s"
INSERT_APPROVAL = """
INSERT INTO approvals (id, conversation_id, action, payload, policy_trace, status, created_at)
VALUES (%s, %s, 'refund', %s, %s, 'pending', %s)
"""
INSERT_REFUND = """
INSERT INTO refunds (id, order_id, amount, reason, status, approval_id, idempotency_key,
                     policy_version, created_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
SET_REFUND_STATUS = "UPDATE refunds SET status = %s, policy_version = %s WHERE id = %s"
SET_APPROVAL_STATUS = "UPDATE approvals SET status = %s WHERE id = %s AND status = %s"
ADD_REFUNDED = "UPDATE order_items SET refunded_amount = refunded_amount + %s WHERE id = %s"


@dataclass(frozen=True)
class RefundCall:
    """The validated arguments of one `request_refund` call."""

    order_id: str
    item_ids: tuple[str, ...]
    amount: Decimal
    reason: RefundReason
    idempotency_key: str
    approval_token: str | None = None


def request_refund(ctx: WriteContext, call: RefundCall) -> ToolOutcome:
    """Decide, then execute, ask for approval, or refuse."""
    lock(ctx.conn, f"refunds:{ctx.identity.customer_id}")
    existing = _refund_by_key(ctx.conn, call.idempotency_key)
    if existing is not None:
        return _retry(ctx, call, existing)
    facts = fetch_refund_facts(ctx.conn, ctx.identity.customer_id, call.order_id, call.item_ids)
    if facts is None:
        return not_found(f"order {call.order_id} with those items")
    return _first_call(ctx, call, facts)


def _first_call(ctx: WriteContext, call: RefundCall, facts: RefundFacts) -> ToolOutcome:
    """No refund with this key yet: execute, refuse, or create a pending approval."""
    decision = _decide(ctx, facts, call)
    if decision.route is Route.AUTO:
        return _execute(ctx, call, facts.items, decision, refund_id=None)
    if decision.route is not Route.APPROVAL:
        return refused(decision, f"Refund on {call.order_id}")
    if call.approval_token is not None:
        return _approval_refused(TokenProblem.UNKNOWN, decision)
    if not conversation_is_customers(ctx.conn, ctx.identity):
        return not_found("conversation for this session")
    return _ask_for_approval(ctx, call, decision)


def _refund_by_key(conn: psycopg.Connection, key: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(REFUND_BY_KEY, (key,)).fetchone()


def _decide(ctx: WriteContext, facts: RefundFacts, call: RefundCall) -> Decision:
    window = refund_window_total(facts.refunds, ctx.now, ctx.policy)
    request = RefundRequest(
        facts.customer,
        facts.order,
        facts.items,
        call.reason,
        call.amount,
        risk_flagged=conversation_risk_flagged(ctx.conn, ctx.identity),
    )
    return decide_refund(request, window, ctx.now, ctx.policy)


def _binding(ctx: WriteContext, call: RefundCall) -> Binding:
    return Binding(ctx.identity.customer_id, call.order_id, call.item_ids, call.amount, call.reason)


def _ask_for_approval(ctx: WriteContext, call: RefundCall, decision: Decision) -> ToolOutcome:
    approval_id, refund_id = next_id(ctx.conn, "AP"), next_id(ctx.conn, "RF")
    trace = decision_data(decision)
    ctx.conn.execute(
        INSERT_APPROVAL,
        (
            approval_id,
            ctx.identity.conversation_id,
            Jsonb(_binding(ctx, call).as_payload()),
            Jsonb(trace),
            ctx.now,
        ),
    )
    ctx.conn.execute(
        INSERT_REFUND,
        (
            refund_id,
            call.order_id,
            call.amount,
            call.reason.value,
            "pending_approval",
            approval_id,
            call.idempotency_key,
            decision.policy_version,
            ctx.now,
        ),
    )
    return _needs_approval(approval_id, refund_id, call.order_id, trace)


def _needs_approval(
    approval_id: str, refund_id: str, order_id: str, trace: dict[str, Any]
) -> ToolOutcome:
    return ToolOutcome(
        code=NEEDS_APPROVAL,
        data={"approval_id": approval_id, "refund_id": refund_id, **trace},
        policy_version=str(trace["policy_version"]),
        summary=f"Refund on {order_id} needs a specialist's approval ({approval_id}).",
    )


def _retry(ctx: WriteContext, call: RefundCall, row: dict[str, Any]) -> ToolOutcome:
    same = (
        row["customer_id"] == ctx.identity.customer_id
        and row["order_id"] == call.order_id
        and row["amount"] == call.amount
        and row["reason"] == call.reason.value
    )
    if not same:
        return _key_reused()
    if row["status"] != "pending_approval":
        return _finished(row)
    return _resume(ctx, call, row)


def _key_reused() -> ToolOutcome:
    return ToolOutcome(
        code=INVALID_ARGUMENT,
        data={"fields": ["idempotency_key"]},
        summary="Invalid argument: idempotency_key was used for a different request.",
    )


def _finished(row: dict[str, Any]) -> ToolOutcome:
    """A refund that already ended; normally the stored result answers before this."""
    code = OK if row["status"] == "completed" else POLICY_DENIED
    data = {"refund_id": row["id"], "order_id": row["order_id"], "status": row["status"]}
    return ToolOutcome(code=code, data=data, summary=f"Refund {row['id']}: {row['status']}.")


def _stored_approval(
    conn: psycopg.Connection, approval_id: str
) -> tuple[StoredApproval, dict[str, Any]]:
    """The approval (locked) and its policy trace."""
    with conn.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(APPROVAL_BY_ID, (approval_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"pending refund points at a missing approval {approval_id}")
    approval = StoredApproval(
        id=row["id"],
        status=ApprovalStatus(row["status"]),
        payload=row["payload"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
    )
    return approval, row["policy_trace"]


def _resume(ctx: WriteContext, call: RefundCall, row: dict[str, Any]) -> ToolOutcome:
    """A refund waiting for its approval: end it, ask again, or execute with the token."""
    approval, trace = _stored_approval(ctx.conn, row["approval_id"])
    if approval.status is ApprovalStatus.REJECTED:
        return _end_refund(ctx, row, "approval_rejected")
    pending = approval.status is ApprovalStatus.PENDING
    if pending and pending_expired(approval.created_at, ctx.now, ctx.lifetimes):
        ctx.conn.execute(SET_APPROVAL_STATUS, ("expired", approval.id, "pending"))
        return _end_refund(ctx, row, "pending_expired")
    if call.approval_token is None:
        if pending:
            return _needs_approval(approval.id, row["id"], call.order_id, trace)
        return _approval_refused(TokenProblem.NOT_APPROVED, None)
    return _execute_approved(ctx, call, row, (approval, call.approval_token))


def _execute_approved(
    ctx: WriteContext,
    call: RefundCall,
    row: dict[str, Any],
    approved: tuple[StoredApproval, str],
) -> ToolOutcome:
    """Check the token against the pending refund's approval, re-check the policy, execute."""
    approval, token = approved
    by_hash = ctx.conn.execute(APPROVAL_BY_HASH, (hash_token(token),)).fetchone()
    found = approval if by_hash is not None and by_hash[0] == approval.id else None
    problem = check_token(found, _binding(ctx, call), ctx.now, ctx.lifetimes)
    if problem is TokenProblem.EXPIRED:
        return _end_refund(ctx, row, problem.value)
    if problem is not None:
        return _approval_refused(problem, None)
    facts = fetch_refund_facts(
        ctx.conn, ctx.identity.customer_id, call.order_id, call.item_ids, exclude_refund=row["id"]
    )
    if facts is None:
        return not_found(f"order {call.order_id} with those items")
    decision = _decide(ctx, facts, call)
    if decision.route not in {Route.AUTO, Route.APPROVAL}:
        ctx.conn.execute(SET_REFUND_STATUS, ("rejected", decision.policy_version, row["id"]))
        return refused(decision, f"Refund on {call.order_id}")
    used = ctx.conn.execute(SET_APPROVAL_STATUS, ("used", approval.id, "approved"))
    if used.rowcount != 1:
        return _approval_refused(TokenProblem.NOT_APPROVED, None)
    return _execute(ctx, call, facts.items, decision, refund_id=row["id"])


def _end_refund(ctx: WriteContext, row: dict[str, Any], code: str) -> ToolOutcome:
    ctx.conn.execute(SET_REFUND_STATUS, ("rejected", ctx.policy.policy_version, row["id"]))
    return ToolOutcome(
        code=POLICY_DENIED,
        data={"refund_id": row["id"], "rule_ids": ["R5"], "reason_code": code,
              "reason": APPROVAL_TEXT[code]},
        policy_version=ctx.policy.policy_version,
        summary=f"Refund {row['id']}: denied. {APPROVAL_TEXT[code]}",
    )  # fmt: skip


def _approval_refused(problem: TokenProblem, decision: Decision | None) -> ToolOutcome:
    data: dict[str, Any] = {"rule_ids": ["R5"], "reason_code": problem.value}
    data["reason"] = APPROVAL_TEXT[problem]
    version = None if decision is None else decision.policy_version
    return ToolOutcome(
        code=POLICY_DENIED,
        data=data,
        policy_version=version,
        summary=f"Refund not executed. {APPROVAL_TEXT[problem]}",
    )


def allocate(items: Sequence[OrderItem], amount: Decimal) -> list[tuple[str, Decimal]]:
    """Spread `amount` over the items in order, up to each item's refundable amount."""
    left, shares = amount, []
    for item in items:
        share = min(left, item.refundable)
        if share > 0:
            shares.append((item.id, share))
            left -= share
    if left > 0:
        raise ValueError("the amount is more than the items' refundable total")
    return shares


def _execute(
    ctx: WriteContext,
    call: RefundCall,
    items: Sequence[OrderItem],
    decision: Decision,
    refund_id: str | None,
) -> ToolOutcome:
    for item_id, share in allocate(items, call.amount):
        ctx.conn.execute(ADD_REFUNDED, (share, item_id))
    if refund_id is None:
        refund_id = next_id(ctx.conn, "RF")
        ctx.conn.execute(
            INSERT_REFUND,
            (
                refund_id,
                call.order_id,
                call.amount,
                call.reason.value,
                "completed",
                None,
                call.idempotency_key,
                decision.policy_version,
                ctx.now,
            ),
        )
    else:
        ctx.conn.execute(SET_REFUND_STATUS, ("completed", decision.policy_version, refund_id))
    data = {
        "refund_id": refund_id,
        "order_id": call.order_id,
        "amount": money(call.amount),
        "status": "completed",
        "rule_ids": list(decision.rule_ids),
        "policy_version": decision.policy_version,
    }
    return ToolOutcome(
        code=OK,
        data=data,
        policy_version=decision.policy_version,
        summary=f"Refund {refund_id} of {money(call.amount)} on {call.order_id} completed.",
    )


def is_final(outcome: ToolOutcome) -> bool:
    """Whether a retry with the same key must get this outcome back unchanged.

    Executed, escalated and denied refunds are final. `NEEDS_APPROVAL`, a token refusal that
    leaves the refund pending, `NOT_FOUND` and a reused key are not stored.
    """
    if outcome.code in {OK, ESCALATE}:
        return True
    return outcome.code == POLICY_DENIED and outcome.data.get("reason_code") not in RETRYABLE
