# Runbook

What to do when something goes wrong with Relay Support Agents. It covers the four situations in [design §13](design/06-operations-and-cost.md#13-observability-and-operations): suspected abuse, a provider outage, a bad deploy and an approval backlog, plus a few smaller failures.

The demo has one operator, the maintainer, so "page the on-call" means the maintainer gets an email. The AWS parts apply once the demo is deployed ([infrastructure](infrastructure.md)); locally, the same steps work against `make api` and the console at `http://localhost:3000/console`.

## Where to look

| Tool | What it shows | Where |
| --- | --- | --- |
| Ops tab | Kill switches, today's spend, containment, escalation, approval queue time, tool error rate, guard triggers | `/console`, tab Ops ([ops console](ops-console.md)) |
| Audit tab | Every tool call, approval, switch change and privacy request; **Verify chain** | `/console`, tab Audit, or `make verify-audit` |
| Traces | One trace per turn: router decision, agents, handoffs, model calls, tool calls, guard decisions | Langfuse ([observability](observability.md)) |
| Logs | JSON lines with conversation and trace IDs, redacted | CloudWatch log groups `/relay/[service]`, such as `/relay/relay-demo-api`, or the terminal locally |
| Alarms | The four alarms below, by email through SNS | CloudWatch alarms named `relay-demo-*` |
| Uptime | A failed `/healthz` check from outside AWS | The `Uptime` workflow in GitHub Actions |

## Service levels

| SLO (demo) | Target | How it's measured | Gap |
| --- | --- | --- | --- |
| Availability | 99% per month, about 7 hours of downtime | `uptime.yml` asks `/healthz` every 15 minutes | `/healthz` answers when the API process runs; it doesn't check the database, the MCP server or the model providers. The smoke test does, but only on deploy |
| Turn latency | p95 ≤ 8 s | Turn spans in Langfuse; `make load-test` for capacity | No alarm. One API process tops out at about 8 turns per second ([load test](load-test.md)); on the local CPU model a turn takes minutes |
| Approvals | 95% decided within 30 minutes, in staffed hours | Queue time on the Ops tab (median and 90th percentile); the approval-queue alarm | The Ops tab shows the 90th percentile, not the 95th |

## Alarms

| Alarm | Fires when | Go to |
| --- | --- | --- |
| `security-event` | A refused MCP request (bad token or scope), a refused handoff or a likely prompt injection | [Suspected abuse](#suspected-abuse) |
| `approval-queue` | An approval has waited 30 minutes | [Approval backlog](#approval-backlog) |
| `tool-errors` | More than 5% of tool calls failed, for 10 minutes | [Tool errors and the MCP server](#tool-errors-and-the-mcp-server) |
| `daily-cost` | Today's model spend reaches 80% of `DAILY_BUDGET_USD` | [Budget](#budget-reached) |
| AWS Budgets | Actual spend passes $30, then $60, in a month | Check for runaway tasks; consider `terraform destroy` |

## Suspected abuse

Signs: the `security-event` alarm, a spike in guard triggers on the Ops tab, refunds or credits that look wrong, or a report from a specialist.

A staff member who gets "too many sign-in attempts" (HTTP 429) has hit the sign-in limit, `STAFF_LOGIN_ATTEMPTS_PER_MINUTE` attempts per username per minute; it lifts a minute after the last attempt. Many 429s for one username mean someone is guessing its password: rotate it (`make staff-password`, then update `STAFF_ACCOUNTS` and redeploy).

1. **Stop the money.** On the Ops tab, turn **Write tools** off (a lead account is needed). Refunds, cancellations, address changes and credits stop within 10 seconds on every instance; customers who ask for one get a ticket. Support keeps answering. If the agents themselves are misbehaving (for example, leaking data in replies), turn **Agents** off too, so every message gets a ticket and no model is called.
2. **Check the record.** Click **Verify chain** on the Audit tab, or run `make verify-audit`. Then check that no rows were removed from the end: take the latest `audit_head` from the retention job's log (log group `/relay/relay-demo-jobs`, message `audit head`) and run `make verify-audit HEAD=[row_id]:[row_hash]` with it. A broken chain or a missing head means someone with database access changed rows: treat it as a database compromise, rotate the database passwords (Secrets Manager, then redeploy) and keep a snapshot for investigation.
3. **Find what happened.** Filter the Audit tab by the customer or the conversation. Open the turn's trace in Langfuse to see which layer stopped what: the input guard, the tool guard, the handoff guard, the policy engine or the MCP server's scope check. List the money that moved: `SELECT * FROM refunds WHERE customer_id = '[id]' ORDER BY created_at DESC;` and the same for `store_credits`.
4. **Contain the customer.** There is no per-customer freeze in v1. While write tools are off, nothing can move money. If one customer has to be kept out longer, the closest tool is the privacy deletion, which also blocks new conversations; it is irreversible, so use it only if the data should go anyway.
5. **Fix it in code.** A gap goes into `policies/` and `domain/policy.py`, a guard or the MCP server, never into a prompt. Open an issue, fix it with tests, and add the attack to `evals/redteam/attacks/` (labeled by a person).
6. **Turn write tools back on** once the fix is deployed, and watch the guard triggers for an hour.
7. **Write it up** in the issue: what happened, which layer stopped or missed it, and the attack case added.

## Provider outage

Signs: turns ending in a fixed "I've passed your case to a person on our team" message with a ticket, `LlmProviderError` in the logs, model-call spans failing in traces.

What already happens on its own:

- Each model call retries with backoff (`LLM_MAX_RETRIES`).
- If a role has a fallback model (`ROUTER_FALLBACK_MODEL` and the like), a refusal or a provider failure retries once on it. The fallback must be the same provider, because the conversation's earlier turns came from that provider.
- If that fails too, code opens a ticket and sends a fixed message. It never loops back into an agent. A held action stays pending and the customer is told.

What to do:

1. Check the provider's status page. If only one model is down, set that role's fallback to another model of the same provider and restart the API (a redeploy in AWS).
2. If the whole provider is down for more than a few minutes, turn **Agents** off so customers get a ticket right away instead of waiting for retries to fail.
3. Switching provider for a role (for example, Anthropic to OpenAI) is a config change of the role's model and its key. Run `make eval-smoke` first: the prompts were tuned on one provider.
4. When it recovers, turn the agents back on and work through the tickets opened during the outage.

## Bad deploy

Signs: the Deploy workflow failed, the smoke test failed, error rates rose right after a deploy.

What already happens on its own: ECS's circuit breaker rolls back a deployment whose tasks never become healthy, and if the tasks are healthy but the smoke test fails, `deploy.yml` puts both services back on the task definitions they ran before.

If a bad release got through anyway:

1. Find the previous revisions: `aws ecs list-task-definitions --family-prefix [family] --sort DESC` lists them newest first, and `aws ecs describe-services --cluster [cluster] --services [service] --query 'services[].taskDefinition'` shows the one running.
2. Roll back each service: `aws ecs update-service --cluster [cluster] --service [service] --task-definition [family]:[previous-revision]`, then `aws ecs wait services-stable --cluster [cluster] --services [service]`.
3. Run the smoke test against the demo: `uv run python tests/smoke/run.py [demo-url]`.
4. Revert the commit on `main` with a pull request, so the next deploy doesn't bring it back.

Migrations aren't rolled back. A release's migrations must work with the release before it ("add first, remove later"), so rolling back the services is enough.

## Approval backlog

Signs: the `approval-queue` alarm, queue time rising on the Ops tab, customers waiting on held refunds.

What already happens on its own:

- After `APPROVAL_LEAD_MINUTES` (30), code opens a ticket for a team lead, once, and tells the customer, with the ticket number.
- After the policy's `pending_ttl_hours` (24), the approval expires, the action doesn't run, and the customer is told.
- An approval token expires 24 hours after a specialist approves (`token_ttl_hours`).

What to do:

1. Work the queue oldest first on the Approvals tab. Each card shows the policy trace, the order facts and any risk flag; decide on those, not on the case summary, which is AI-written.
2. If the queue keeps growing faster than it can be worked, turn **Write tools** off for a while: no new refunds reach the queue, and customers get tickets instead.
3. If one customer floods the queue, treat it as [suspected abuse](#suspected-abuse).
4. Lowering the approval limits to cut the queue is a policy change: a new file in `policies/`, chosen by a person.

## Tool errors and the MCP server

If the MCP server is unreachable, the customer is told the order system can't be reached and offered a person; a ticket can't be opened until it's back, because only the MCP server writes tickets ([chaos tests](../tests/integration/test_chaos.py)). Check the MCP service's tasks and logs; ECS restarts failed tasks. `RATE_LIMITED` errors mean one token passed `MCP_RATE_LIMIT_PER_MINUTE`: look at that conversation's trace.

## Database down

The API answers with errors and the alarms fire. RDS has automated backups; restore with point-in-time recovery to a new instance and point the secrets at it. Locally, `make up`, then `make seed` (which rebuilds the synthetic store).

## Budget reached

At 100% of `DAILY_BUDGET_USD`, every new message gets a ticket (`budget_exhausted`) until 00:00 UTC. Check the Ops tab's cost per conversation and the traces for a conversation that loops or a model change that raised costs. Raising the cap is a settings change and an API restart.
