"""The agent API (design §10): chat with SSE, confirmations, secure input, approvals, audit.

Identity comes from the session token only: a customer session is bound to one persona and
one conversation, and every customer route checks the path's conversation against it. Staff
routes need a staff session. Agents get their own MCP tokens from the runtime, never these.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from relay_support_agents.agents.contracts import ResultStatus
from relay_support_agents.agents.conversation import Conversation, TurnReply
from relay_support_agents.agents.guards.input import PatternScorer, mask_pii
from relay_support_agents.agents.resume import Resume, ResumeKind
from relay_support_agents.agents.state import CaseState, Speaker
from relay_support_agents.agents.wiring import Who
from relay_support_agents.api import store
from relay_support_agents.api.activity import describe
from relay_support_agents.api.admin import AdminDeps, admin_router
from relay_support_agents.api.events import Before, Event, action_id, card, done, turn_events
from relay_support_agents.api.notify import Resolved, already_resolved, publish, subscribe
from relay_support_agents.api.ops import AuditFilter, audit_search
from relay_support_agents.api.privacy import privacy_router
from relay_support_agents.api.runtime import Runtime, mcp_unreachable
from relay_support_agents.api.sessions import (
    Kind,
    Principal,
    SessionError,
    SessionTokens,
    check_password,
)
from relay_support_agents.api.settings import ApiSettings, CodeDelivery
from relay_support_agents.domain.address_drafts import AddressInput, create_draft
from relay_support_agents.domain.approvals import Decision, approve, reject
from relay_support_agents.domain.policy import ApprovalLifetimes
from relay_support_agents.domain.secure_input import AddressCheck, create, verify
from relay_support_agents.mcp_server.auth import AgentName, AuthError, bearer_token
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.observability.tracing import Observation, span

logger = logging.getLogger(__name__)
ERROR_TEXT = "Something went wrong on our side, and nothing was changed. Please try again."
UNREACHABLE_TEXT = (
    "I can't reach our order system right now, so I can't check or change anything. "
    "Please try again in a minute, or choose Talk to a human and a person on our team "
    "will pick this up."
)
YES, NO = "yes", "no"


@dataclass(frozen=True)
class ApiDeps:
    """Everything the routes need; built once at startup (`build_api`)."""

    runtime: Runtime
    sessions: SessionTokens
    api: ApiSettings
    lifetimes: ApprovalLifetimes
    lead_minutes: int
    listen_url: str
    injection_threshold: float  # a ticket summary scoring at least this gets a warning
    listen_options: str = ""
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    admin: AdminDeps | None = None  # the ops console's switches, metrics and demo reset


# --- request bodies (strict: unknown fields are refused) -------------------------------------


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartConversation(Body):
    persona: Annotated[str, Field(pattern=r"^C-[0-9]{3,}$")]


class StaffLogin(Body):
    username: Annotated[str, Field(min_length=1, max_length=64)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class SendMessage(Body):
    text: Annotated[str, Field(max_length=10_000)]


class Confirmation(Body):
    confirmed: bool


class AddressForm(AddressInput):
    """The secure address form; never typed into the chat, never shown to a model as text."""


class SecureCode(Body):
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class ApprovalDecision(Body):
    approved: bool
    reason: Annotated[str, Field(min_length=1, max_length=500)]


# --- sessions --------------------------------------------------------------------------------


def principal_from(deps: ApiDeps, authorization: str | None) -> Principal:
    try:
        return deps.sessions.verify(bearer_token(authorization))
    except (SessionError, AuthError) as error:
        raise HTTPException(401, "a valid session is required") from error


def customer_in(principal: Principal, conversation_id: str) -> Who:
    """The session's own conversation, or 404 (never confirm another conversation exists)."""
    if principal.kind is not Kind.CUSTOMER or principal.conversation_id != conversation_id:
        raise HTTPException(404, "conversation not found")
    return Who(conversation_id, principal.subject)


def staff_only(principal: Principal) -> Principal:
    if principal.kind is not Kind.STAFF:
        raise HTTPException(403, "staff only")
    return principal


# --- the turn stream -------------------------------------------------------------------------

Run = Callable[[Conversation], Awaitable[TurnReply]]


def sse(events: AsyncIterator[str]) -> StreamingResponse:
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(events, media_type="text/event-stream", headers=headers)


async def secure_input_event(deps: ApiDeps, case: CaseState) -> Event | None:
    """Start a code check for the held address change; the code goes to the customer only."""
    pending = case.pending_action
    if pending is None or pending.request.address_draft_id is None:
        return None
    check = AddressCheck(
        case.customer_id, pending.request.order_id, pending.request.address_draft_id
    )

    def start() -> tuple[str, str]:
        with deps.runtime.connect() as conn:
            return create(conn, check, deps.clock())

    request_id, code = await anyio.to_thread.run_sync(start)
    data: dict[str, Any] = {"request_id": request_id}
    if deps.api.code_delivery == CodeDelivery.DEMO:
        data["demo_text_message"] = code  # the demo's stand-in for an SMS; never logged
    return Event("secure_input_required", data)


async def follow_up(deps: ApiDeps, reply: TurnReply, case: CaseState) -> list[Event]:
    """Status changes and the secure-input step after a turn."""
    result = reply.result
    status = "escalated" if case.escalated else "active"
    if result is not None and result.status is ResultStatus.NEEDS_APPROVAL:
        status = "waiting_approval"

    def save() -> None:
        with deps.runtime.connect() as conn:
            store.set_status(conn, case.conversation_id, status)

    await anyio.to_thread.run_sync(save)
    if result is not None and result.status is ResultStatus.NEEDS_SECURE_INPUT:
        event = await secure_input_event(deps, case)
        return [event] if event else []
    return []


async def turn_stream(deps: ApiDeps, who: Who, run: Run) -> AsyncIterator[str]:
    """Tool activity as it happens, then the turn's events, then `done` (or `error`)."""
    send, receive = anyio.create_memory_object_stream[Event](64)

    async def activity(agent: AgentName, tool: str) -> None:
        await send.send(
            Event("tool_activity", {"agent": agent.value, "text": describe(agent, tool)})
        )

    async def produce() -> None:
        async with send:
            try:
                async with deps.runtime.conversation(who, activity) as conversation:
                    earlier = await conversation.case()
                    reply = await run(conversation)
                    case = await conversation.case()
                if case is None:
                    raise RuntimeError("no case after the turn")
                before = Before(earlier.ticket_id if earlier else None)
                for event in turn_events(reply, case, before, deps.lead_minutes):
                    await send.send(event)
                for event in await follow_up(deps, reply, case):
                    await send.send(event)
                await send.send(done(reply))
            except Exception as error:
                if not mcp_unreachable(error):
                    logger.exception("turn failed", extra={"event": "api.turn_failed",
                                     "error": type(error).__name__})  # fmt: skip
                    await send.send(Event("error", {"text": ERROR_TEXT}))
                    return
                logger.warning("MCP server unreachable", extra={"event": "api.mcp_unreachable"})
                await send.send(Event("token", {"text": UNREACHABLE_TEXT}))
                await send.send(Event("done", {"agents": [], "offer_human": True}))

    async with anyio.create_task_group() as group:
        group.start_soon(produce)
        async with receive:
            async for event in receive:
                yield event.encode()


async def resolved_stream(deps: ApiDeps, who: Who, approval_id: str | None) -> AsyncIterator[str]:
    """Open while an approval is pending; ends after its outcome, from whichever instance.

    The chat opens it on `approval_pending` (or on load, when one is pending) and closes it
    on `done`, so an idle chat holds no database connection. It listens before it says it
    is connected; with `approval_id`, an outcome published before that is replayed.
    """
    async with subscribe(deps.listen_url, who.conversation_id, deps.listen_options) as outcomes:
        yield ": connected\n\n"
        missed = await missed_outcome(deps, who, approval_id) if approval_id else None
        if missed is not None:
            for event in outcome_events(missed):
                yield event
            return
        async for resolved in outcomes:
            if approval_id in (None, resolved.approval_id):
                for event in outcome_events(resolved):
                    yield event
                return


async def missed_outcome(deps: ApiDeps, who: Who, approval_id: str) -> Resolved | None:
    """The approval's outcome if it was published before the stream listened."""

    def read() -> tuple[dict[str, Any] | None, store.Owner | None]:
        with deps.runtime.connect() as conn:
            return store.approval(conn, approval_id), store.owner(conn, who.conversation_id)

    approval, owner = await anyio.to_thread.run_sync(read)
    if approval is None or owner is None or owner.customer_id != who.customer_id:
        return None
    last = await deps.runtime.last_turn(who)
    return already_resolved(who.conversation_id, approval_id, approval, owner.status, last)


def outcome_events(resolved: Resolved) -> list[str]:
    events = [
        Event(
            "approval_resolved",
            {"approval_id": resolved.approval_id, "approved": resolved.approved},
        ).encode()
    ]
    for word in resolved.reply.split(" ") if resolved.reply else []:
        events.append(Event("token", {"text": f"{word} "}).encode())
    if resolved.reference:
        data = {"reference": resolved.reference, "text": resolved.reply}
        events.append(Event("receipt", data).encode())
    events.append(Event("done", {"agents": []}).encode())
    return events


# --- views -----------------------------------------------------------------------------------


def transcript(case: CaseState | None, *, masked: bool) -> list[dict[str, str]]:
    lines = case.transcript if case else ()
    return [
        {
            "speaker": line.speaker.value,
            "text": mask_pii(line.text)[0]
            if masked and line.speaker is Speaker.CUSTOMER
            else line.text,
        }
        for line in lines
    ]


def conversation_view(case: CaseState | None, status: str, *, staff: bool) -> dict[str, Any]:
    shown = card(case) if case else None
    return {
        "status": status,
        "transcript": transcript(case, masked=staff),
        "confirmation": shown.data if shown else None,
        "pending_approval": case.pending_approval if case else None,
        "ticket_id": case.ticket_id if case else None,
        "summary": list(case.events) if case and staff else None,
    }


def ticket_view(row: dict[str, Any], injection_threshold: float) -> dict[str, Any]:
    """A ticket for a specialist: PII masked, labelled AI-generated, and flagged when its
    summary reads like instructions (an attacker's words the Escalation agent passed on)."""
    flagged = PatternScorer().score(row["summary"]) >= injection_threshold
    return {
        **row,
        "summary": mask_pii(row["summary"])[0],
        "summary_label": "AI-generated",
        "summary_flagged": flagged,
    }


def queue_item(row: dict[str, Any], now: datetime, sla_minutes: int) -> dict[str, Any]:
    age = (now - row["created_at"]).total_seconds() / 60
    return {
        "approval_id": row["id"],
        "conversation_id": row["conversation_id"],
        "action": row["action"],
        "amount": row["payload"].get("amount"),
        "order_id": row["payload"].get("order_id"),
        "risk_flags": list(row["risk_flags"]),
        "created_at": row["created_at"].isoformat(),
        "age_minutes": round(age, 1),
        "sla_minutes": sla_minutes,
        "sla_breached": age >= sla_minutes,
    }


# --- the app ---------------------------------------------------------------------------------


def build_api(deps: ApiDeps) -> FastAPI:  # noqa: PLR0915 - one route per endpoint
    app = FastAPI(title="Relay Support Agents API", version="1.0.1")
    sign_ins = RateLimiter(deps.api.staff_login_attempts_per_minute)  # per username, per process
    if deps.api.web_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(deps.api.web_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    async def principal(authorization: Annotated[str | None, Header()] = None) -> Principal:
        return principal_from(deps, authorization)

    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias

    async def db[T](work: Callable[..., T], *args: Any) -> T:
        def call() -> T:
            with deps.runtime.connect() as conn:
                return work(conn, *args)

        return await anyio.to_thread.run_sync(call)

    async def live(caller: Principal, conversation_id: str) -> Who:
        """The caller's own conversation, unless its data was deleted (410)."""
        who = customer_in(caller, conversation_id)
        if await db(store.deleted, conversation_id):
            raise HTTPException(410, "this conversation's data was deleted")
        return who

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/conversations")
    async def start(body: StartConversation) -> dict[str, str]:
        """Start a conversation as a demo persona; the session is bound to it."""
        if body.persona not in deps.api.demo_personas:
            raise HTTPException(404, "unknown persona")
        if await db(store.customer_deleted, body.persona):
            raise HTTPException(410, "this customer's data was deleted")
        conversation_id = await db(store.create_conversation, body.persona, "multi")
        who = Principal(Kind.CUSTOMER, body.persona, conversation_id)
        token = deps.sessions.mint(who, deps.clock())
        return {"conversation_id": conversation_id, "customer_id": body.persona,
                "session_token": token}  # fmt: skip

    @app.post("/v1/staff/session")
    async def staff_login(body: StaffLogin) -> dict[str, str | bool]:
        if not sign_ins.allow(body.username, deps.clock()):
            raise HTTPException(429, "too many sign-in attempts; try again in a minute")
        stored = deps.api.staff_accounts.get(body.username)
        if not await anyio.to_thread.run_sync(check_password, stored, body.password):
            raise HTTPException(401, "wrong username or password")
        lead = body.username in deps.api.staff_leads
        token = deps.sessions.mint(Principal(Kind.STAFF, body.username, lead=lead), deps.clock())
        return {"username": body.username, "lead": lead, "session_token": token}

    @app.get("/v1/conversations/{conversation_id}")
    async def read_conversation(conversation_id: str, caller: Caller) -> dict[str, Any]:
        found = await db(store.owner, conversation_id)
        staff = caller.kind is Kind.STAFF
        if found is None or (not staff and caller.conversation_id != conversation_id):
            raise HTTPException(404, "conversation not found")
        who = Who(conversation_id, found.customer_id)
        case = await deps.runtime.case(who)
        return {
            "conversation_id": conversation_id,
            **conversation_view(case, found.status, staff=staff),
        }

    @app.post("/v1/conversations/{conversation_id}/messages")
    async def message(conversation_id: str, body: SendMessage, caller: Caller) -> StreamingResponse:
        who = await live(caller, conversation_id)
        return sse(turn_stream(deps, who, lambda c: c.respond(body.text)))

    @app.post("/v1/conversations/{conversation_id}/handoff")
    async def handoff(conversation_id: str, caller: Caller) -> StreamingResponse:
        who = await live(caller, conversation_id)
        return sse(turn_stream(deps, who, lambda c: c.hand_off()))

    @app.post("/v1/conversations/{conversation_id}/confirmations/{action}")
    async def confirm(
        conversation_id: str, action: str, body: Confirmation, caller: Caller
    ) -> StreamingResponse:
        """Confirm or decline the card on screen; it must still be the pending action."""
        who = await live(caller, conversation_id)
        case = await deps.runtime.case(who)
        pending = case.pending_action if case else None
        if (
            pending is None
            or pending.confirmed
            or action_id(conversation_id, pending.request) != action
        ):
            raise HTTPException(409, "that action is no longer waiting for confirmation")
        answer = YES if body.confirmed else NO
        return sse(turn_stream(deps, who, lambda c: c.respond(answer)))

    @app.post("/v1/conversations/{conversation_id}/addresses")
    async def address(conversation_id: str, body: AddressForm, caller: Caller) -> dict[str, str]:
        """A new shipping address from the secure form; the agents see only its draft ID."""
        who = await live(caller, conversation_id)
        draft_id = await db(create_draft, who.customer_id, AddressInput(**body.model_dump()))
        await deps.runtime.add_address_draft(who, draft_id)
        return {"address_draft_id": draft_id}

    @app.post("/v1/conversations/{conversation_id}/secure-input/{request_id}")
    async def secure_input(
        conversation_id: str, request_id: str, body: SecureCode, caller: Caller
    ) -> StreamingResponse:
        """Check the one-time code in code; the code never reaches a model, log or trace."""
        who = await live(caller, conversation_id)
        ok = await db(verify, request_id, who.customer_id, body.code, deps.clock())
        if not ok:
            raise HTTPException(400, "that code didn't work; check it and try again")
        event = Resume(ResumeKind.SECURE_INPUT)
        return sse(turn_stream(deps, who, lambda c: c.resume(event)))

    @app.get("/v1/conversations/{conversation_id}/events")
    async def events(
        conversation_id: str,
        caller: Caller,
        approval_id: Annotated[str | None, Query(pattern=r"^AP-[0-9]+$")] = None,
    ) -> StreamingResponse:
        """Stays open; approval outcomes arrive here whichever instance handled them.

        Pass the awaited `approval_id` to get its outcome even if it was decided before the
        stream opened.
        """
        who = customer_in(caller, conversation_id)
        return sse(resolved_stream(deps, who, approval_id))

    @app.get("/v1/approvals")
    async def approvals(
        caller: Caller, status: Annotated[str, Query(pattern="^pending$")] = "pending"
    ) -> list[dict[str, Any]]:
        staff_only(caller)
        now = deps.clock()
        return [queue_item(row, now, deps.lead_minutes) for row in await db(store.pending_queue)]

    @app.get("/v1/approvals/{approval_id}")
    async def approval_detail(approval_id: str, caller: Caller) -> dict[str, Any]:
        staff_only(caller)
        row = await db(store.approval, approval_id)
        if row is None:
            raise HTTPException(404, "approval not found")
        conversation_id, customer_id = row["conversation_id"], row["customer_id"]
        case = await deps.runtime.case(Who(conversation_id, customer_id))
        order_id = row["payload"].get("order_id", "")
        return {
            **queue_item(row, deps.clock(), deps.lead_minutes),
            "status": row["status"],
            "decided_by": row["decided_by"],
            "payload": row["payload"],
            "policy_trace": row["policy_trace"],
            "order": await db(store.order_facts, order_id, customer_id),
            "signals": await db(store.customer_signals, customer_id),
            "agent_path": await db(store.handoffs, conversation_id),
            "tickets": [
                ticket_view(t, deps.injection_threshold)
                for t in await db(store.tickets, conversation_id)
            ],
            "case_summary": list(case.events) if case else [],
            "transcript": transcript(case, masked=True),
        }

    @app.post("/v1/approvals/{approval_id}/decision")
    async def decide(approval_id: str, body: ApprovalDecision, caller: Caller) -> dict[str, Any]:
        """Record the decision with the approver, resume the conversation, tell its stream."""
        staff = staff_only(caller)
        row = await db(store.approval, approval_id)
        if row is None or row["status"] != "pending":
            raise HTTPException(409, "this approval is not pending")
        decision = Decision(approval_id, staff.subject, body.reason)
        now = deps.clock()

        def record(conn: Any) -> str | bool | None:
            outcome = (
                approve(conn, decision, now, deps.lifetimes)
                if body.approved
                else reject(conn, decision, now)
            )
            if outcome:
                store.audit_decision(conn, store.DecisionRecord(staff.subject, approval_id,
                                     row["conversation_id"], body.approved), now)  # fmt: skip
            return outcome

        outcome = await db(record)
        if not outcome:
            raise HTTPException(409, "this approval is not pending")
        token = outcome if isinstance(outcome, str) else None
        who = Who(row["conversation_id"], row["customer_id"])
        kind = ResumeKind.APPROVED if body.approved else ResumeKind.REJECTED
        waited = {
            "langfuse.session.id": who.conversation_id,
            "relay.approval_id": approval_id,
            "relay.approval.approved": body.approved,
            "relay.approval.wait_seconds": (now - row["created_at"]).total_seconds(),
        }
        with span("approval.decision", Observation.CHAIN, waited):
            async with deps.runtime.conversation(who) as conversation:
                reply = await conversation.resume(Resume(kind, approval_id), token)
        reference = reply.result.reference if reply.result else None
        resolved = Resolved(who.conversation_id, approval_id, body.approved, reply.text, reference)
        # Active first: a stream that sees the conversation active replays the saved turn,
        # and one that still sees it waiting was already listening for this notice.
        await db(store.set_status, who.conversation_id, "active")
        await db(publish, resolved)
        return {"approval_id": approval_id, "approved": body.approved, "decided_by": staff.subject,
                "reply": reply.text}  # fmt: skip

    @app.get("/v1/audit")
    async def audit(
        caller: Caller,
        conversation_id: Annotated[str | None, Query(pattern=r"^CV-[0-9]+$")] = None,
        customer_id: Annotated[str | None, Query(pattern=r"^C-[0-9]{3,}$")] = None,
        tool: Annotated[str | None, Query(pattern=r"^[a-z_]{1,64}$")] = None,
    ) -> list[dict[str, Any]]:
        """The newest entries (500 at most), by conversation, customer or tool name."""
        staff_only(caller)
        return await db(audit_search, AuditFilter(conversation_id, customer_id, tool))

    def full_transcript(case: CaseState | None) -> list[dict[str, str]]:
        return transcript(case, masked=False)

    app.include_router(privacy_router(deps.runtime, principal, deps.clock, full_transcript))
    if deps.admin is not None:
        app.include_router(admin_router(deps.admin, principal))
    return app
