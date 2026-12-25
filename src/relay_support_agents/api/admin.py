"""The ops console's routes (#45): switches, metrics, the audit chain check, the demo reset.

Any staff session can read; only a lead (`STAFF_LEADS`) can flip a switch or reset the demo,
and every switch change is in the audit log with the lead's name. The web console asks for
confirmation before it calls a lead route; the API doesn't rely on that.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, model_validator

from relay_support_agents.agents.wiring import Connect
from relay_support_agents.api import ops
from relay_support_agents.api.sessions import Kind, Principal
from relay_support_agents.api.switches import SWITCH_TTL, SwitchCache, effective
from relay_support_agents.db.seed.reseed import reseed
from relay_support_agents.domain.audit import ActorType, AuditEntry, append, hash_args
from relay_support_agents.domain.switches import Switch, SwitchState, set_switch

Reseed = Callable[[str, datetime], str]


@dataclass(frozen=True)
class AdminDeps:
    """What the ops routes need; `switches` is the same cache the turns read."""

    connect: Connect
    switches: SwitchCache
    daily_budget_usd: Decimal
    reset_database_url: str | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    reseed: Reseed = reseed


class KillSwitch(BaseModel):
    """Turn the agents or the write tools on or off; at least one of the two."""

    model_config = ConfigDict(extra="forbid")

    agent: bool | None = None
    write_tools: bool | None = None

    @model_validator(mode="after")
    def one_at_least(self) -> "KillSwitch":
        if self.agent is None and self.write_tools is None:
            raise ValueError("give agent, write_tools or both")
        return self


def staff(principal: Principal) -> Principal:
    if principal.kind is not Kind.STAFF:
        raise HTTPException(403, "staff only")
    return principal


def lead(principal: Principal) -> Principal:
    if not staff(principal).lead:
        raise HTTPException(403, "only a lead can do this")
    return principal


def switch_view(state: SwitchState, budget: Decimal, caller: Principal) -> dict[str, Any]:
    now = effective(state, budget)
    return {
        "agent_enabled": state.agent_enabled,
        "write_tools_enabled": state.write_tools_enabled,
        "agents_running": now.agent_enabled,
        "agents_off_reason": now.agents_off.value if now.agents_off else None,
        "spent_today_usd": str(state.spent_today_usd),
        "daily_budget_usd": str(budget),
        "over_budget": now.over_budget,
        "updated_by": state.updated_by,
        "updated_at": state.updated_at.isoformat() if state.updated_at else None,
        "cache_seconds": int(SWITCH_TTL.total_seconds()),
        "can_change": caller.lead,
    }


def audit_reset(conn: Any, who: str, fingerprint: str, now: datetime) -> None:
    append(
        conn,
        AuditEntry(
            ts=now,
            actor_type=ActorType.STAFF,
            actor_id=f"staff:{who}",
            action="demo_reset",
            args_hash=hash_args({"dataset_hash": fingerprint}),
            result_code="OK",
        ),
    )


def admin_router(deps: AdminDeps, principal: Callable[..., Awaitable[Principal]]) -> APIRouter:
    router = APIRouter()
    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias

    async def db[T](work: Callable[..., T], *args: Any) -> T:
        def call() -> T:
            with deps.connect() as conn:
                return work(conn, *args)

        return await anyio.to_thread.run_sync(call)

    async def fresh_state() -> SwitchState:
        deps.switches.invalidate()
        return await anyio.to_thread.run_sync(deps.switches.current)

    @router.get("/v1/admin/switches")
    async def switches(caller: Caller) -> dict[str, Any]:
        """The switches as the next turn will see them, and today's spend."""
        staff(caller)
        state = await anyio.to_thread.run_sync(deps.switches.current)
        return switch_view(state, deps.daily_budget_usd, caller)

    @router.post("/v1/admin/kill-switch")
    async def kill_switch(body: KillSwitch, caller: Caller) -> dict[str, Any]:
        """Flip the switches; this instance applies it at once, others within 10 s."""
        who = lead(caller).subject
        changes = [(Switch.AGENT, body.agent), (Switch.WRITE_TOOLS, body.write_tools)]
        now = deps.clock()
        for switch, enabled in changes:
            if enabled is not None:
                await db(set_switch, switch, enabled, who, now)
        return switch_view(await fresh_state(), deps.daily_budget_usd, caller)

    @router.post("/v1/admin/reset-demo")
    async def reset_demo(caller: Caller) -> dict[str, str]:
        """Rebuild the demo store from the seed; off unless DEMO_RESET_DATABASE_URL is set."""
        who = lead(caller).subject
        if deps.reset_database_url is None:
            raise HTTPException(503, "the demo reset is off here (DEMO_RESET_DATABASE_URL)")
        now = deps.clock()
        url = deps.reset_database_url
        fingerprint = await anyio.to_thread.run_sync(deps.reseed, url, now)
        await db(audit_reset, who, fingerprint, now)
        await fresh_state()
        return {"dataset_hash": fingerprint, "reset_by": who, "reset_at": now.isoformat()}

    @router.get("/v1/admin/metrics")
    async def metrics(
        caller: Caller, days: Annotated[int, Query(ge=1, le=90)] = 7
    ) -> dict[str, Any]:
        """The ops dashboard: rates, queue time, tool errors, guard triggers, cost."""
        staff(caller)
        now = deps.clock()
        numbers = await db(ops.metrics, now - timedelta(days=days))
        state = await anyio.to_thread.run_sync(deps.switches.current)
        return {
            "days": days,
            **numbers,
            "spent_today_usd": str(state.spent_today_usd),
            "daily_budget_usd": str(deps.daily_budget_usd),
        }

    @router.post("/v1/admin/audit/verify")
    async def verify(caller: Caller) -> dict[str, Any]:
        """Recompute the whole audit chain; reports the first row that doesn't fit."""
        staff(caller)
        return await db(ops.verify_audit)

    return router
