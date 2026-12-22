"""What every tool shares: its dependencies, a strict schema and one result format.

`strict_tool` builds an SDK tool whose argument model forbids unknown arguments, so the
published schema has `additionalProperties: false` and a call with an extra argument is
refused with `INVALID_ARGUMENT` (naming the field) and audited like any other call. Each tool
returns structured JSON plus a one-line summary (design §8.3).
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from mcp.server.mcpserver.tools.base import Tool
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, UntitledJsonSchema
from mcp_types import CallToolResult, ContentBlock, TextContent, ToolAnnotations
from pydantic import ConfigDict, Field, ValidationError

from relay_support_agents.domain.policy import PolicyConfig
from relay_support_agents.mcp_server.auth import Identity
from relay_support_agents.mcp_server.tool_audit import (
    AuditSink,
    Connect,
    ToolAccess,
    ToolOutcome,
    run_tool,
)

OK = "OK"
NOT_FOUND = "NOT_FOUND"
INVALID_ARGUMENT = "INVALID_ARGUMENT"
READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

Clock = Callable[[], datetime]
Handler = Callable[[Identity], ToolOutcome]


@dataclass(frozen=True)
class ToolDeps:
    """What the tools need from outside: the database, the audit sink, the policy, a clock."""

    connect: Connect
    sink: AuditSink
    policy: PolicyConfig
    clock: Clock

    def call(self, access: ToolAccess, args: Mapping[str, Any], handler: Handler) -> CallToolResult:
        """Run one call through the scope check and the audit record, then render it."""
        return render(run_tool(access, args, handler, sink=self.sink, now=self.clock()))


def render(outcome: ToolOutcome) -> CallToolResult:
    """Structured JSON plus a one-line summary; any code but `OK` is a tool error."""
    result = outcome.as_result()
    content: list[ContentBlock] = [
        TextContent(type="text", text=outcome.summary or outcome.code),
        TextContent(type="text", text=json.dumps(result, default=str, sort_keys=True)),
    ]
    if outcome.code != OK:
        return CallToolResult(content=content, is_error=True)
    return CallToolResult(content=content, structured_content=result)


def invalid_fields(error: ValidationError) -> list[str]:
    """The argument names a validation error is about; never the rejected values."""
    return sorted({str(item["loc"][0]) if item["loc"] else "arguments" for item in error.errors()})


class StrictTool(Tool):
    """A tool that refuses unknown or malformed arguments as an audited `INVALID_ARGUMENT`."""

    access: ToolAccess = Field(exclude=True)
    deps: ToolDeps = Field(exclude=True)

    async def run(self, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            self.fn_metadata.validate_arguments(arguments)
        except ValidationError as error:
            fields = invalid_fields(error)
            outcome = ToolOutcome(
                code=INVALID_ARGUMENT,
                data={"fields": fields},
                summary=f"Invalid argument: {', '.join(fields)}.",
            )
            return self.deps.call(self.access, arguments, lambda _identity: outcome)
        return await super().run(arguments, *args, **kwargs)


def _forbid_extra(model: type[ArgModelBase]) -> type[ArgModelBase]:
    config = ConfigDict(**{**model.model_config, "extra": "forbid"})
    return type(model.__name__, (model,), {"model_config": config, "__module__": model.__module__})


def strict_tool(
    fn: Callable[..., CallToolResult],
    *,
    access: ToolAccess,
    deps: ToolDeps,
    description: str,
    annotations: ToolAnnotations,
) -> StrictTool:
    """An SDK tool for `fn` with a strict argument model and schema."""
    base = Tool.from_function(
        fn, name=access.action, description=description, annotations=annotations
    )
    arg_model = _forbid_extra(base.fn_metadata.arg_model)
    parameters = arg_model.model_json_schema(by_alias=True, schema_generator=UntitledJsonSchema)
    parameters.pop("title", None)
    fields = {name: getattr(base, name) for name in Tool.model_fields}
    return StrictTool(
        **{
            **fields,
            "parameters": parameters,
            "fn_metadata": base.fn_metadata.model_copy(update={"arg_model": arg_model}),
            "access": access,
            "deps": deps,
        }
    )
