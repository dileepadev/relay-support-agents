"""Which MCP tools each agent loads (policies/PERMISSIONS.md, "Owning agents").

A tool is listed for an agent only if the agent's token carries the tool's scope; a test
checks that against the server. The MCP server checks the scope again on every call.
"""

from collections.abc import Mapping
from types import MappingProxyType

from relay_support_agents.mcp_server.auth import AgentName

READ_TOOLS = (
    "get_customer_profile",
    "list_orders",
    "get_order",
    "get_shipment_tracking",
    "get_product_reviews",
    "search_help_center",
    "check_refund_eligibility",
)
WRITE_TOOLS = ("request_refund", "cancel_order", "update_shipping_address", "issue_store_credit")

AGENT_TOOLS: Mapping[AgentName, tuple[str, ...]] = MappingProxyType(
    {
        AgentName.ROUTER: (),
        # DEMO ONLY (#35): Support loses two read tools, so success drops
        AgentName.SUPPORT: tuple(
            t for t in READ_TOOLS if t not in ("get_product_reviews", "check_refund_eligibility")
        ),
        AgentName.ACTIONS: ("check_refund_eligibility", *WRITE_TOOLS),
        AgentName.ESCALATION: ("get_customer_profile", "get_order", "escalate_to_human"),
        AgentName.SINGLE: (*READ_TOOLS, *WRITE_TOOLS, "escalate_to_human"),
    }
)
