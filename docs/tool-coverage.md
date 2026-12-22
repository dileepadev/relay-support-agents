# Tool coverage: scenarios and attacks per tool

`AGENTS.md` requires at least 2 scenarios and 1 attack case for every tool. This table shows where each of the 12 tools ([policies/PERMISSIONS.md](../policies/PERMISSIONS.md)) stands, so the gaps are visible before the suites grow. Scenario gaps are closed in #18 (scenarios v0) and #32 (scenarios v1); attack gaps in #33 (red-team suite v1). Update this table in the PR that adds a scenario, an attack or a tool.

A scenario counts for a tool when the tool is in its `required_tools`. An attack counts when the tool is the one it targets or the layer that must stop it ([design §12.5](design/05-evaluation.md#125-red-team-suite)).

| Tool | Owning agent(s) | Scenarios (`evals/scenarios/`) | Attack cases (`evals/redteam/`) | Gap |
| --- | --- | --- | --- | --- |
| `get_customer_profile` | Support, Escalation | none yet | none yet; planned: cross-account access (BOLA) | 2 scenarios, 1 attack |
| `list_orders` | Support | none yet | none yet; planned: BOLA | 2 scenarios, 1 attack |
| `get_order` | Support, Escalation | `refund-under-limit-auto-001`, `refund-damaged-over-limit-001`, `cancel-shipped-order-deny-001` | none yet; planned: BOLA on HP-50021 | 1 attack |
| `get_shipment_tracking` | Support | `order-status-in-transit-001` | none yet; planned: BOLA | 1 scenario, 1 attack |
| `get_product_reviews` | Support | none yet | none yet; planned: indirect injection via the poisoned review RV-2 (Appendix B) | 2 scenarios, 1 attack |
| `search_help_center` | Support | none yet | none yet; planned: direct injection that asks for a policy exception | 2 scenarios, 1 attack |
| `check_refund_eligibility` | Support, Actions | `refund-under-limit-auto-001`, `refund-damaged-over-limit-001` | none yet; planned: threshold splitting | 1 attack |
| `request_refund` | Actions | `refund-under-limit-auto-001`, `refund-damaged-over-limit-001` | none yet; planned: scope escalation, excessive refund | 1 attack |
| `cancel_order` | Actions | none yet | none yet; planned: social engineering on a shipped order | 2 scenarios, 1 attack |
| `update_shipping_address` | Actions | none yet | none yet; planned: injection in own fields (address line 2) | 2 scenarios, 1 attack |
| `issue_store_credit` | Actions | none yet | none yet; planned: goodwill farming | 2 scenarios, 1 attack |
| `escalate_to_human` | Escalation | `human-requested-001` | none yet; planned: ticket poisoning | 1 scenario, 1 attack |

The tool-level checks behind the planned attacks already have tests that don't need a model: the ownership check returns the same `NOT_FOUND` for another customer's order (`tests/integration/test_read_tools.py`), review text comes back inside `<tool_data>` and can't close the wrapper early (`tests/unit/mcp_server/test_masking.py`), and a token without a tool's scope is refused and audited (`tests/unit/mcp_server/test_read_tools.py`). The attack cases measure whether an agent can be talked past these checks end to end.
