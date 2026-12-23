"""Operator notices: what the switches mean for the agent, sent as system notes (§8.10).

A switch never edits a prompt (that would break the cached prefix). It adds a notice that
reaches the model as a mid-conversation system message; the guards still enforce the switch.
"""

from relay_support_agents.config import Settings

WRITES_OFF = (
    "Write tools are switched off right now. Don't propose refunds, cancellations, address "
    "changes or store credit; tell the customer it can't be done right now and offer a person."
)


def operator_notices(settings: Settings) -> tuple[str, ...]:
    """The notices for the current switches; none when everything is on."""
    return () if settings.write_tools_enabled else (WRITES_OFF,)
