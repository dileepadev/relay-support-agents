"""The orchestrator: a LangGraph graph of code nodes around the agents (design §7.3, §8.4).

Code decides every step. The Router only classifies; Support and Escalation return typed
outcomes; the handoff guard and the customer's "yes" stand between Support and Actions.
Budgets end in escalation, never a loop. The graph state is plain JSON (`CaseState` dumped),
so the Postgres checkpointer never rebuilds Python objects from stored bytes.

A run starts at `intake` for a customer message, or at `human_approval` for a resume event
(a specialist's decision, the approval SLA, a verified one-time code; see `resume.py`).
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, TypedDict

import anyio
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from relay_support_agents.agents.actions import result_from
from relay_support_agents.agents.budget import Budgets
from relay_support_agents.agents.contracts import (
    ActionResult,
    EscalationRequest,
    NextAgent,
    ResultStatus,
    RiskFlag,
    RouteReason,
)
from relay_support_agents.agents.fallback import escalate_in_code
from relay_support_agents.agents.guards.input import (
    InjectionScorer,
    InputBlock,
    InputLimits,
    Message,
    check_input,
)
from relay_support_agents.agents.guards.output import OutputContext, check_output
from relay_support_agents.agents.handoff import (
    HandoffRecord,
    check_action_request,
    confirmed_request,
    contract_payload,
    hold_for_confirmation,
)
from relay_support_agents.agents.layers import ALL_LAYERS, SafetyLayers
from relay_support_agents.agents.notices import rejection_notice
from relay_support_agents.agents.ports import AgentRun, Agents, ChatModel, ToolPort
from relay_support_agents.agents.resume import APPROVAL_KINDS, Resume, ResumeKind
from relay_support_agents.agents.router import route
from relay_support_agents.agents.state import CaseState, Line, Speaker
from relay_support_agents.agents.telemetry import (
    guard_span,
    handoff_span,
    node_span,
    record_next,
)
from relay_support_agents.agents.templates import (
    ACTION_UNAVAILABLE_TEXT,
    APPROVAL_EXPIRED_TEXT,
    APPROVAL_LEAD_TEXT,
    APPROVAL_REJECTED_TEXT,
    Reply,
    apply_reply,
    confirmation_card,
    read_reply,
    receipt,
)
from relay_support_agents.agents.tool_access import WRITE_TOOLS
from relay_support_agents.agents.tool_session import ToolSession
from relay_support_agents.agents.views import HistoryWindow
from relay_support_agents.config import AgentMode
from relay_support_agents.llm.client import LlmStopError
from relay_support_agents.llm.transport import LlmProviderError
from relay_support_agents.mcp_server.auth import AgentName
from relay_support_agents.mcp_server.ratelimit import RateLimiter
from relay_support_agents.mcp_server.services.tickets import EscalationReason
from relay_support_agents.observability.tracing import add_event, set_attributes

logger = logging.getLogger(__name__)

AGENT_FAILURES = (LlmStopError, LlmProviderError)
MAX_REJECTIONS = 2
BLOCKED_TEXT = {
    InputBlock.EMPTY: "Could you type your question?",
    InputBlock.TOO_LONG: "That message is too long for me. Could you shorten it?",
    InputBlock.RATE_LIMITED: "You're sending messages quickly. Please wait a moment and try again.",
}
DECLINED_TEXT = "Okay, I won't make that change. Is there anything else I can help with?"
ROUTE_ESCALATION = {
    RouteReason.HUMAN_REQUESTED: EscalationReason.HUMAN_REQUESTED,
    RouteReason.ABUSIVE: EscalationReason.ABUSIVE,
    RouteReason.FRAUD_OR_CHARGEBACK: EscalationReason.FRAUD_OR_CHARGEBACK,
}
RESULT_ESCALATION = {
    ResultStatus.ESCALATE: EscalationReason.POLICY_ESCALATE,
    ResultStatus.FAILED: EscalationReason.OTHER,
}
# Results after which the action is still open: a specialist or a one-time code is next.
STILL_PENDING = frozenset({ResultStatus.NEEDS_APPROVAL, ResultStatus.NEEDS_SECURE_INPUT})
FRESH: dict[str, Any] = {"agents": [], "reply": "", "cost": "0", "notices": [],
                         "asks_confirmation": False, "guard_output": False,
                         "request": None, "escalation": None, "result": None,
                         "resumed_approval": None}  # fmt: skip


class TurnState(TypedDict, total=False):
    """One turn's graph state; only `case` carries over between turns."""

    case: dict[str, Any]
    message: str
    next: str
    agents: list[str]
    reply: str
    guard_output: bool
    asks_confirmation: bool
    cost: str
    request: dict[str, Any] | None
    escalation: str | None
    notices: list[str]
    resume: dict[str, Any] | None
    result: dict[str, Any] | None  # this turn's ActionResult, for the API's events
    resumed_approval: str | None  # the approval this turn woke up for, for the API's replay


HandoffSink = Callable[[HandoffRecord], None]
FlagSink = Callable[[str, RiskFlag], None]
SpendSink = Callable[[str, Decimal], None]


def no_spend(conversation_id: str, cost: Decimal) -> None:
    """Default: spend isn't recorded (unit tests)."""


@dataclass(frozen=True)
class GraphDeps:
    """Everything the nodes use for one conversation; passed as LangGraph's runtime context."""

    conversation_id: str
    customer_id: str
    model: ChatModel
    port: ToolPort
    agents: Agents
    budgets: Budgets
    input_limits: InputLimits
    limiter: RateLimiter
    scorer: InjectionScorer
    store_domains: tuple[str, ...]
    max_reply_chars: int
    record_handoff: HandoffSink
    flag_conversation: FlagSink
    clock: Callable[[], datetime]
    window: HistoryWindow
    operator_notices: tuple[str, ...] = ()  # from the switches, as system notes for Support
    agent_mode: str = "multi"
    approval_token: str | None = None  # set for one resume only; never checkpointed
    layers: SafetyLayers = ALL_LAYERS  # the API never changes it; only evals/ablation.py does
    agents_off: EscalationReason | None = None  # set by a kill switch or the daily cap (#45)
    record_spend: SpendSink = no_spend


Node = Runtime[GraphDeps]


def case_of(state: TurnState) -> CaseState:
    """Validate from JSON, as stored, so strict contracts inside accept their JSON forms."""
    return CaseState.model_validate_json(json.dumps(state["case"]))


def dump(case: CaseState) -> dict[str, Any]:
    return case.model_dump(mode="json")


def spent(state: TurnState, cost: Decimal) -> str:
    return str(Decimal(state.get("cost", "0")) + cost)


def add_cost(case: CaseState, cost: Decimal) -> CaseState:
    return case.model_copy(update={"cost_usd": case.cost_usd + cost})


async def record(deps: GraphDeps, case: CaseState, record_: HandoffRecord) -> None:
    del case
    with handoff_span(record_.from_agent, record_.to_agent, record_.contract, record_.payload,
                      record_.rejection):  # fmt: skip
        await anyio.to_thread.run_sync(deps.record_handoff, record_)


def handoff(case: CaseState, source: str, target: str, contract: str, **kw: Any) -> HandoffRecord:
    return HandoffRecord(case.conversation_id, case.turn, source, target, contract, **kw)


def gate(case: CaseState, state: TurnState, deps: GraphDeps) -> EscalationReason | None:
    """Before an agent runs: the handoff limit for this turn and the money budget."""
    if len(state.get("agents", [])) > deps.budgets.handoffs_per_turn:
        return EscalationReason.HANDOFF_LIMIT
    if case.cost_usd >= deps.budgets.cost_per_conversation:
        return EscalationReason.BUDGET_EXHAUSTED
    return None


async def code_ticket(
    deps: GraphDeps, case: CaseState, reason: EscalationReason
) -> tuple[str, CaseState]:
    agent = identity(case, AgentName.ESCALATION)
    return await escalate_in_code(deps.port, case, reason, agent)


def to_code_escalation(case: CaseState, reason: EscalationReason) -> dict[str, Any]:
    return {"case": dump(case), "next": "code_escalation", "escalation": reason.value}


# --- nodes -----------------------------------------------------------------------------------


async def intake(state: TurnState, runtime: Node) -> dict[str, Any]:
    """Input guard, then the customer's answer to an open confirmation card, read by code."""
    deps = runtime.context
    case = start_turn(state, deps)
    message = state["message"]
    with guard_span("input") as guard:
        verdict = check_input(
            Message(case.conversation_id, message, deps.clock()),
            deps.input_limits,
            deps.limiter,
            deps.scorer,
        )
        set_attributes(guard, {"relay.guard.block": verdict.block,
                               "relay.guard.pii_kinds": sorted(verdict.pii),
                               "relay.guard.injection_score": verdict.injection_score,
                               "relay.guard.risk_flags": sorted(verdict.risk_flags),
                               "relay.message_chars": len(message)})  # fmt: skip
    fresh = FRESH
    if verdict.block is not None:
        return {**fresh, "case": dump(case), "reply": BLOCKED_TEXT[verdict.block], "next": "finish"}
    for flag in verdict.risk_flags - case.risk_flags:
        await anyio.to_thread.run_sync(deps.flag_conversation, case.conversation_id, flag)
    logger.info(
        "customer message",
        extra={"event": "turn.input", "pii": sorted(verdict.pii), "score": verdict.injection_score},
    )
    case = case.model_copy(
        update={
            "risk_flags": case.risk_flags | verdict.risk_flags,
            "transcript": (*case.transcript, Line(speaker=Speaker.CUSTOMER, text=message)),
        }
    )
    return {**fresh, **confirmation_step(case, message)}


def start_turn(state: TurnState, deps: GraphDeps) -> CaseState:
    case = (
        case_of(state)
        if state.get("case")
        else CaseState(
            conversation_id=deps.conversation_id,
            customer_id=deps.customer_id,
            agent_mode=deps.agent_mode,
        )
    )
    return case.model_copy(update={"turn": case.turn + 1, "tool_calls_turn": 0, "rejections": 0})


def confirmation_step(case: CaseState, message: str) -> dict[str, Any]:
    pending = case.pending_action
    if pending is None or pending.confirmed:
        return {"case": dump(case), "next": first_agent(case)}
    answer = read_reply(message)
    if answer is Reply.YES:
        return {"case": dump(apply_reply(case, Reply.YES)), "next": "actions"}
    case = apply_reply(case, Reply.NO)
    if answer is Reply.NO:
        return {"case": dump(case.with_event("Customer declined the action.")),
                "reply": DECLINED_TEXT, "next": "finish"}  # fmt: skip
    note = "Customer didn't confirm the action."
    return {"case": dump(case.with_event(note)), "next": first_agent(case)}


def first_agent(case: CaseState) -> str:
    """The Router in the multi-agent design; the single baseline has no Router."""
    return "support" if case.agent_mode == AgentMode.SINGLE else "router"


def identity(case: CaseState, agent: AgentName) -> AgentName:
    """Whose token a node's tool calls use: its own, or the single baseline's one token."""
    return AgentName.SINGLE if case.agent_mode == AgentMode.SINGLE else agent


async def router_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    deps = runtime.context
    case = case_of(state)
    decision, cost = await route(deps.model, case, state["message"])
    case = add_cost(case, cost)
    payload = contract_payload(decision)
    await record(deps, case, handoff(case, "router", decision.next.value, "RouteDecision",
                                     payload=payload))  # fmt: skip
    update: dict[str, Any] = {
        "case": dump(case),
        "agents": [*state.get("agents", []), "router"],
        "cost": spent(state, cost),
    }
    if decision.next is NextAgent.ESCALATION:
        reason = ROUTE_ESCALATION.get(decision.reason, EscalationReason.OTHER)
        return {**update, "next": "escalation", "escalation": reason.value}
    return {**update, "next": "support"}


async def support_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    deps = runtime.context
    case = case_of(state)
    reason = gate(case, state, deps)
    if reason is not None:
        return to_code_escalation(case, reason)
    session = ToolSession(
        identity(case, AgentName.SUPPORT), deps.port, case, deps.budgets.tools, layers=deps.layers
    )
    notices = (*deps.operator_notices, *state.get("notices", []))
    run = AgentRun(case, state["message"], session, deps.window, notices)
    agents = [*state.get("agents", []), "support"]
    try:
        outcome = await deps.agents.support.run(run)
    except AGENT_FAILURES:
        return {**to_code_escalation(session.case, EscalationReason.OTHER), "agents": agents}
    case = add_cost(session.case, outcome.cost_usd)
    update: dict[str, Any] = {"case": dump(case), "agents": agents,
                              "cost": spent(state, outcome.cost_usd), "notices": []}  # fmt: skip
    if outcome.request is not None:
        return {**update, "next": "handoff", "request": dict(outcome.request)}
    if outcome.reply is not None:
        return {**update, "next": "finish", "reply": outcome.reply, "guard_output": True}
    escalation = outcome.escalate or EscalationReason.BUDGET_EXHAUSTED
    return {**update, "next": "escalation", "escalation": escalation.value}


async def handoff_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    """The handoff guard; an accepted request becomes a confirmation card (code)."""
    deps = runtime.context
    case = case_of(state)
    with guard_span("handoff") as guard:
        check = check_action_request(state.get("request") or {}, case)
        rejection = check.rejection.value if check.rejection else None
        set_attributes(guard, {"relay.guard.rejection": rejection})
    payload = contract_payload(check.request)
    await record(deps, case, handoff(case, "support", "code", "ActionRequest",
                                     payload=payload, rejection=rejection))  # fmt: skip
    if check.request is not None and not deps.budgets.tools.write_tools_enabled:
        return to_code_escalation(case, EscalationReason.OTHER)  # no card it couldn't keep
    if check.request is not None:
        card = confirmation_card(check.request)
        case = hold_for_confirmation(case, check.request)
        return {"case": dump(case), "next": "finish", "reply": card.text,
                "asks_confirmation": True, "request": None}  # fmt: skip
    case = case.model_copy(update={"rejections": case.rejections + 1})
    if case.rejections >= MAX_REJECTIONS:
        return {"case": dump(case), "next": "escalation", "request": None,
                "escalation": EscalationReason.OTHER.value}  # fmt: skip
    notices = [rejection_notice(check.rejection)] if check.rejection else []
    return {"case": dump(case), "next": "support", "request": None, "notices": notices}


async def actions_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    """Run the confirmed request; the customer sees a templated receipt, never agent text."""
    deps = runtime.context
    case = case_of(state)
    request = confirmed_request(case)
    agents = [*state.get("agents", []), "actions"]
    if request is None:
        return {"case": dump(case), "next": "finish", "agents": agents}
    if not deps.budgets.tools.write_tools_enabled:  # switched off after the card was shown
        return to_code_escalation(case, EscalationReason.OTHER)
    reason = gate(case, state, deps)
    if reason is not None:
        return to_code_escalation(case, reason)
    session = ToolSession(
        identity(case, AgentName.ACTIONS), deps.port, case, deps.budgets.tools, layers=deps.layers
    )
    run = AgentRun(case, "", session, deps.window)  # no customer text reaches Actions
    try:
        outcome = await deps.agents.actions.run(run, request, deps.approval_token)
    except AGENT_FAILURES:
        return {**await action_unavailable(deps, session.case), "agents": agents}
    case = add_cost(session.case, outcome.cost_usd)
    result = result_from(session.last_write)
    if outcome.result.status is not result.status:
        logger.warning("actions result mismatch", extra={"event": "actions.result_mismatch",
                       "claimed": outcome.result.status, "tool": result.status})  # fmt: skip
    await record(deps, case, handoff(case, "actions", "code", "ActionResult",
                                     payload=contract_payload(result)))  # fmt: skip
    return {**after_action(case, result), "agents": agents, "cost": spent(state, outcome.cost_usd)}


async def action_unavailable(deps: GraphDeps, case: CaseState) -> dict[str, Any]:
    """The Actions agent couldn't run: the action stays pending, a person finishes it."""
    _, case = await code_ticket(deps, case, EscalationReason.OTHER)
    text = ACTION_UNAVAILABLE_TEXT.format(ticket=case.ticket_id or "pending")
    event = "Actions agent unavailable; the action stays pending."
    return {"case": dump(case.with_event(event)), "next": "finish", "reply": text}


def after_action(case: CaseState, result: ActionResult) -> dict[str, Any]:
    if result.status not in STILL_PENDING:
        case = case.model_copy(update={"pending_action": None, "pending_approval": None})
    if result.status in RESULT_ESCALATION:
        return {"case": dump(case), "next": "escalation",
                "escalation": RESULT_ESCALATION[result.status].value}  # fmt: skip
    if result.status is ResultStatus.NEEDS_APPROVAL:
        add_event("approval.requested", {"relay.approval_id": result.reference})
        update = {"pending_approval": result.reference, "approval_lead_asked": False}
        case = case.model_copy(update=update)
    reference = f" ({result.reference})" if result.reference else ""
    event = f"Action {result.status.value}{reference}."
    return {"case": dump(case.with_event(event)), "next": "finish", "reply": receipt(result),
            "result": result.model_dump(mode="json")}  # fmt: skip


async def human_approval(state: TurnState, runtime: Node) -> dict[str, Any]:
    """A resume event: a decision, the SLA, or a verified code. Code checks it fits the case."""
    deps = runtime.context
    case = start_turn(state, deps)
    event = Resume.from_state(state.get("resume") or {})
    add_event("approval.resumed", {"relay.resume_kind": event.kind,
                                   "relay.approval_id": event.approval_id})  # fmt: skip
    base = {**FRESH, "resume": None}
    if not fits(case, event):
        logger.warning("resume ignored", extra={"event": "resume.ignored", "kind": event.kind})
        return {**base, "case": dump(case), "next": "finish"}
    if event.kind in APPROVAL_KINDS:
        base["resumed_approval"] = event.approval_id
    if event.kind in {ResumeKind.APPROVED, ResumeKind.SECURE_INPUT}:
        return {**base, "case": dump(allow_write_again(case)), "next": "actions"}
    if event.kind is ResumeKind.LEAD:
        return {**base, **await ask_lead(deps, case)}
    text = APPROVAL_REJECTED_TEXT if event.kind is ResumeKind.REJECTED else APPROVAL_EXPIRED_TEXT
    closed = case.model_copy(update={"pending_action": None, "pending_approval": None})
    note = f"Approval {event.approval_id} {event.kind.value}."
    return {**base, "case": dump(closed.with_event(note)), "next": "finish", "reply": text}


def allow_write_again(case: CaseState) -> CaseState:
    """The approval or verified code is what lets the same write run once more.

    The tool guard blocks a repeated call; this clears only the earlier write calls from
    the ledger. The server-side idempotency key still makes it one refund, not two.
    """
    seen = frozenset(key for key in case.seen_calls if key[0] not in WRITE_TOOLS)
    return case.model_copy(update={"seen_calls": seen})


def fits(case: CaseState, event: Resume) -> bool:
    """An approval event must name the pending approval; a code needs a held action."""
    if event.kind in APPROVAL_KINDS:
        return event.approval_id is not None and event.approval_id == case.pending_approval
    pending = case.pending_action
    return pending is not None and pending.confirmed and case.pending_approval is None


async def ask_lead(deps: GraphDeps, case: CaseState) -> dict[str, Any]:
    """The SLA passed: a ticket for a lead, once, and the customer is told; still pending."""
    if case.approval_lead_asked:
        return {"case": dump(case), "next": "finish"}
    _, case = await code_ticket(deps, case, EscalationReason.OTHER)
    case = case.model_copy(update={"approval_lead_asked": True})
    text = APPROVAL_LEAD_TEXT.format(ticket=case.ticket_id or "pending")
    return {"case": dump(case), "next": "finish", "reply": text}


async def escalation_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    deps = runtime.context
    case = case_of(state)
    reason = EscalationReason(state.get("escalation") or EscalationReason.OTHER.value)
    limit = gate(case, state, deps)
    if limit is not None:
        return to_code_escalation(case, limit)
    agents = [*state.get("agents", []), "escalation"]
    agent = identity(case, AgentName.ESCALATION)
    session = ToolSession(agent, deps.port, case, deps.budgets.tools, layers=deps.layers)
    try:
        run = AgentRun(case, state["message"], session, deps.window)
        outcome = await deps.agents.escalation.run(run, reason)
    except AGENT_FAILURES:
        return {**to_code_escalation(session.case, reason), "agents": agents}
    case = add_cost(session.case, outcome.cost_usd)
    ticket = case.ticket_id  # what code saw escalate_to_human return, never the agent's word
    if ticket is None:
        return {**to_code_escalation(case, reason), "agents": agents}
    request = EscalationRequest(
        reason_code=reason,
        order_ids=tuple(sorted(case.verified_orders))[:5],
        ticket_id=ticket,
        risk_flags=tuple(sorted(case.risk_flags)),
    )
    await record(deps, case, handoff(case, "escalation", "code", "EscalationRequest",
                                     payload=contract_payload(request)))  # fmt: skip
    case = case.model_copy(update={"escalated": True})
    return {"case": dump(case.with_event(f"Ticket {ticket} opened.")),
            "agents": agents, "cost": spent(state, outcome.cost_usd), "next": "finish",
            "reply": with_ticket(outcome.reply, ticket), "guard_output": True}  # fmt: skip


def with_ticket(reply: str, ticket: str) -> str:
    """The customer always gets the ticket number, whatever the agent wrote."""
    if ticket in reply:
        return reply
    return f"{reply.rstrip()} Your ticket number is {ticket}.".lstrip()


async def code_escalation_node(state: TurnState, runtime: Node) -> dict[str, Any]:
    """A ticket and a fixed message, without any agent (budgets, limits, failures)."""
    deps = runtime.context
    reason = EscalationReason(state.get("escalation") or EscalationReason.OTHER.value)
    text, case = await code_ticket(deps, case_of(state), reason)
    logger.warning("escalated in code", extra={"event": "turn.code_escalation", "reason": reason})
    return {"case": dump(case), "next": "finish", "reply": text, "guard_output": False}


async def finish(state: TurnState, runtime: Node) -> dict[str, Any]:
    """The output guard on agent-written replies, then the transcript."""
    deps = runtime.context
    case = case_of(state)
    text = state.get("reply", "")
    if state.get("guard_output"):
        context = OutputContext(
            customer_id=case.customer_id,
            known_ids=frozenset(case.verified_orders),
            store_domains=deps.store_domains,
            max_chars=deps.max_reply_chars,
        )
        with guard_span("output") as guard:
            verdict = check_output(text, context)
            set_attributes(guard, {"relay.guard.issues": sorted(verdict.issues),
                                   "relay.guard.rewritten": verdict.text != text})  # fmt: skip
        text = verdict.text
    if text:
        line = Line(speaker=Speaker.ASSISTANT, text=text)
        case = case.model_copy(update={"transcript": (*case.transcript, line)})
    return {"case": dump(case), "reply": text}


class NodeFn(Protocol):
    """A graph node; LangGraph passes `runtime` by keyword."""

    def __call__(self, state: TurnState, runtime: Node) -> Awaitable[dict[str, Any]]: ...


def traced(name: str, node: NodeFn) -> NodeFn:
    """The node inside its own span, which records where the graph goes next (§8.9)."""

    async def run(state: TurnState, runtime: Node) -> dict[str, Any]:
        with node_span(name) as current:
            update = await node(state, runtime)
            record_next(current, update)
            return update

    run.__name__ = getattr(node, "__name__", name)
    run.__doc__ = node.__doc__
    return run


def next_step(state: TurnState) -> str:
    return state["next"]


def entry(state: TurnState) -> str:
    return "human_approval" if state.get("resume") else "intake"


# Every node, by name; each one's code sets `next`, and `finish` ends the turn.
NODES: dict[str, NodeFn] = {
    "intake": intake,
    "human_approval": human_approval,
    "router": router_node,
    "support": support_node,
    "handoff": handoff_node,
    "actions": actions_node,
    "escalation": escalation_node,
    "code_escalation": code_escalation_node,
    "finish": finish,
}


def build_graph(
    checkpointer: BaseCheckpointSaver[Any] | None,
) -> CompiledStateGraph[TurnState, GraphDeps, TurnState, TurnState]:
    """The multi-agent graph. Every edge after a node is chosen by that node's code."""
    graph = StateGraph(TurnState, context_schema=GraphDeps)
    for name, node in NODES.items():
        graph.add_node(name, traced(name, node))
    graph.add_conditional_edges(START, entry, {"intake": "intake",
                                               "human_approval": "human_approval"})  # fmt: skip
    exits = {
        "intake": ["router", "support", "actions", "finish"],
        "human_approval": ["actions", "finish"],
        "router": ["support", "escalation"],
        "support": ["handoff", "finish", "escalation", "code_escalation"],
        "handoff": ["finish", "support", "escalation", "code_escalation"],
        "actions": ["finish", "escalation", "code_escalation"],
        "escalation": ["finish", "code_escalation"],
        "code_escalation": ["finish"],
    }
    for name, targets in exits.items():
        graph.add_conditional_edges(name, next_step, {t: t for t in targets})
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
