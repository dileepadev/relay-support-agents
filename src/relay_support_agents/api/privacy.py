"""The privacy routes (#46, design §15): export or delete one customer's data, staff only.

An export holds every stored row about the customer plus their conversations' transcripts,
unmasked: it is the customer's own data, for a data-subject request. A deletion anonymizes
the personal fields in the database (`privacy_anonymize_customer`), deletes the transcripts
from the checkpoints, and leaves the audit log alone, so its hash chain still verifies. Both
are in the audit log with the staff member who asked.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Path

from relay_support_agents.agents.state import CaseState
from relay_support_agents.agents.wiring import Who
from relay_support_agents.api.runtime import Runtime
from relay_support_agents.api.sessions import Kind, Principal
from relay_support_agents.domain.privacy import (
    anonymize_customer,
    audit_request,
    conversation_ids,
    export_customer,
    mark_transcripts_deleted,
)

CustomerId = Annotated[str, Path(pattern=r"^C-[0-9]{3,}$")]
Transcript = Callable[[CaseState | None], list[dict[str, str]]]


def privacy_router(
    runtime: Runtime,
    principal: Callable[..., Awaitable[Principal]],
    clock: Callable[[], datetime],
    transcript: Transcript,
) -> APIRouter:
    router = APIRouter()
    Caller = Annotated[Principal, Depends(principal)]  # noqa: N806 - a type alias

    async def db[T](work: Callable[..., T], *args: Any) -> T:
        def call() -> T:
            with runtime.connect() as conn:
                return work(conn, *args)

        return await anyio.to_thread.run_sync(call)

    def staff(caller: Principal) -> str:
        if caller.kind is not Kind.STAFF:
            raise HTTPException(403, "staff only")
        return caller.subject

    @router.get("/v1/privacy/customers/{customer_id}/export")
    async def export(customer_id: CustomerId, caller: Caller) -> dict[str, Any]:
        """Everything stored about one customer, with their transcripts; nobody else's."""
        who = staff(caller)
        data = await db(export_customer, customer_id)
        if data is None:
            raise HTTPException(404, "customer not found")
        transcripts = []
        for row in data["conversations"]:
            case = await runtime.case(Who(row["id"], customer_id))
            transcripts.append({"conversation_id": row["id"], "transcript": transcript(case)})
        now = clock()
        await db(audit_request, who, "privacy_export", customer_id, now)
        return {"exported_at": now.isoformat(), **data, "transcripts": transcripts}

    @router.delete("/v1/privacy/customers/{customer_id}")
    async def delete(customer_id: CustomerId, caller: Caller) -> dict[str, Any]:
        """Anonymize the customer and delete their transcripts; safe to repeat."""
        who = staff(caller)
        now = clock()

        def anonymize(conn: Any) -> list[str] | None:
            with conn.transaction():
                if not anonymize_customer(conn, customer_id, now):
                    return None
                audit_request(conn, who, "privacy_delete", customer_id, now)
                return conversation_ids(conn, customer_id)

        ids = await db(anonymize)
        if ids is None:
            raise HTTPException(404, "customer not found")
        for conversation_id in ids:  # if this stops partway, a repeat finishes the job
            await runtime.forget(conversation_id)
        await db(mark_transcripts_deleted, ids, now)
        return {"customer_id": customer_id, "deleted_at": now.isoformat(),
                "conversations": len(ids), "deleted_by": who}  # fmt: skip

    return router
