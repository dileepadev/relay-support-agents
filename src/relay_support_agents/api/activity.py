"""What the customer sees while tools run: the agent and a plain description, never arguments."""

from relay_support_agents.mcp_server.auth import AgentName

DOING = {
    "get_customer_profile": "looking up your account",
    "list_orders": "looking up your orders",
    "get_order": "checking your order",
    "get_shipment_tracking": "checking the shipment",
    "get_product_reviews": "reading product details",
    "search_help_center": "checking our policies",
    "check_refund_eligibility": "checking what can be refunded",
    "request_refund": "submitting the refund",
    "cancel_order": "cancelling the order",
    "update_shipping_address": "updating the address",
    "issue_store_credit": "issuing store credit",
    "escalate_to_human": "handing your case to a person",
}


def describe(agent: AgentName, tool: str) -> str:
    """ "Support: checking your order…" for a known tool; a generic line otherwise."""
    return f"{agent.value.capitalize()}: {DOING.get(tool, 'working on it')}…"
