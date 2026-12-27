# Ops console

The staff console at `/console` has three tabs: **Approvals** (the specialist queue, #31), **Ops** (kill switches and numbers, #45) and **Audit** (the audit log and its chain check, #45). Any staff account can read all three; only an account listed in `STAFF_LEADS` can flip a switch or reset the demo.

![The Ops tab, asking a lead to confirm turning off the write tools](images/ops-console.png)

## Kill switches

Two switches live in the database (`feature_flags`), so a lead can flip them without a deploy:

| Switch | When it's off |
| --- | --- |
| Write tools (`write_tools_enabled`) | Refunds, cancellations, address changes and store credit stop. A customer who asks for one gets a ticket for a person instead, and no confirmation card. Support still answers and Escalation still hands off. The MCP server refuses every write tool call with `WRITE_TOOLS_DISABLED` as well, whatever the agents do. |
| Agents (`agent_enabled`) | No model is called. Every new message opens a ticket in code (reason `other`) with a fixed message. |

- **How fast:** the API reads the switches at most every 10 seconds. The instance that made the change applies it to the next turn; other instances within 10 seconds. A turn that is already running finishes first.
- **Settings and switches together:** `WRITE_TOOLS_ENABLED` and `AGENT_ENABLED` in the environment still apply. A switch is on only when both the setting and the database say so.
- **A card on screen:** if write tools go off after a customer saw a confirmation card, confirming it opens a ticket instead of running the action.
- **Who did it:** every change is in the audit log as `kill_switch`, with the lead's name and the new state (for example `write_tools_enabled=off`).
- **Confirmation:** the console asks the lead to confirm each change and says what will stop. The API itself only checks that the caller is a lead.

The routes are `GET /v1/admin/switches` (staff) and `POST /v1/admin/kill-switch` (lead), with a body of `{"write_tools": false}`, `{"agent": true}` or both.

## Daily budget cap

Every turn's model cost is added to its conversation (`conversations.cost_usd`) and to the day's total (`daily_spend`, by UTC day). Once the day's total reaches `DAILY_BUDGET_USD`, the agents stop as if their switch were off, and each new message opens a ticket with the reason `budget_exhausted`. They start again at 00:00 UTC, or when a lead raises the cap and restarts the API. The Ops tab shows the spend against the cap.

The cost is the meter's estimate from the token counts and `config/pricing.yaml`, the same number as in the traces. A local model costs $0, so on the local route the cap never triggers.

## Reset the demo

**Reset the demo** puts the demo store back to the seed (`make seed`): conversations, refunds, tickets, approvals, spend and the audit log are emptied and the fixtures loaded again. It needs the owner role's URL in `DEMO_RESET_DATABASE_URL`, because the API's own role can't empty tables; without it the button answers that the reset is off. Leave it unset anywhere but a demo database. The reset itself is the first entry of the new audit log (`demo_reset`).

## The numbers on the Ops tab

For conversations started in the chosen window (24 hours, 7 or 30 days):

| Number | How it's counted |
| --- | --- |
| Containment | Conversations with neither a ticket nor an approval |
| Escalation | Conversations with at least one ticket |
| Needed approval | Conversations with at least one approval request |
| Approved (of decided) | Approved approvals among those approved or rejected |
| Queue time | Median and 90th percentile, from an approval request to its decision |
| Tool error rate | MCP tool calls whose result isn't an answer. `OK`, `POLICY_DENIED`, `ESCALATE`, `NEEDS_APPROVAL` and `NEEDS_SECURE_INPUT` are answers; everything else, such as `RATE_LIMITED` or `INVALID_ARGUMENT`, is an error |
| Guard triggers | Handoffs the handoff guard rejected, by reason, and conversations the input guard flagged, by risk flag. Tool-guard blocks are on the turn's trace (`docs/observability.md`) |
| Cost per conversation | Mean of `conversations.cost_usd` |

Every number comes from tables the API can already read; the route is `GET /v1/admin/metrics?days=7`.

## Audit view

The Audit tab searches the audit log by conversation, customer or tool name (the newest 500 entries that match), through `GET /v1/audit`. **Verify chain** recomputes every row's hash, as `make verify-audit` does, and reports the first row that doesn't fit: a row someone changed or deleted breaks the chain from that row on. It can't see rows removed from the end of the chain; for that, run `make verify-audit HEAD=[row_id]:[row_hash]` with the latest head from the retention job's log (#154).

![The Audit tab, filtered by customer, after a chain check](images/audit-view.png)
