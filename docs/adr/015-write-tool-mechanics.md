---
status: proposed
date: 2026-12-22
---

# Write-tool mechanics: approval tokens, idempotency, the conversation claim and one-time codes

## Context and problem statement

ADR 005 ([design §25](../design/10-decisions-and-deliverables.md#25-architecture-decision-records)) chose single-use approval tokens bound to the refund's parameters, with the policy re-checked at execution. The design doesn't say how the token is made, stored and checked, how a retry returns the original result, where a write gets its conversation from, or how the one-time code for an address change stays out of the model's context. The five write tools (#16) need an answer to each.

## Considered options

- **Approval token:** (a) a random opaque token, stored only as a SHA-256 hash on the approval row; (b) a signed JWT carrying the binding, with a second signing key.
- **Idempotency:** (a) a `tool_results` table with the final result of each key; (b) the unique `idempotency_key` columns on `refunds`, `store_credits` and `tickets` alone.
- **Conversation:** (a) a required `conversation_id` claim in the per-agent token; (b) a tool argument; (c) nullable `conversation_id` columns.
- **One-time code:** (a) the API creates and verifies a `secure_input_requests` row and the MCP server only consumes a verified one; (b) Multi Round-Trip Requests (`InputRequiredResult`), with the agent API's MCP client answering.

## Decision outcome

Chosen options: **1a, 2a, 3a and 4a**.

1. **Opaque token, hash on the approval.** `domain/approvals.py` makes a 32-byte random token when the specialist approves and stores only its hash in `approvals.token_hash`. `request_refund` accepts it only if the hash matches the pending refund's own approval, the approval is `approved`, its payload equals the refund (customer, order, sorted items, amount, reason), and it is within `token_ttl_hours`. It then marks the approval `used` (`WHERE status = 'approved'`) in the same transaction as the refund. Altered tokens have no matching hash; reused ones find the approval `used`. No second key to manage, and nothing in the token can be decoded.
2. **Stored results.** Every write runs in one transaction holding an advisory lock on its key. A final result (executed, denied, escalated) is stored with the customer, the tool and the hash of the other arguments; a retry gets it back only if all three match, and `INVALID_ARGUMENT` otherwise. `NEEDS_APPROVAL`, `NEEDS_SECURE_INPUT` and token refusals that leave a refund pending aren't stored, so the same key can finish the action later. The unique columns stay as a second guard.
3. **Conversation claim.** Approvals and tickets need a conversation, and the model must never choose it, for the same reason as the customer (R11). The token now requires `conversation_id` (`CV-` and digits), and audit records carry it. Approvals and tickets are created only if that conversation belongs to the token's customer.
4. **API-owned code checks.** The code never reaches the MCP server: the API creates the check, sends the code, verifies what the customer types in the secure field (5 attempts, 10 minutes, constant-time compare) and stores only the hash. `update_shipping_address` returns `NEEDS_SECURE_INPUT` until a verified, unused check for that customer, order and draft exists, then consumes it. Multi Round-Trip Requests would also keep the code out of the model, but they need the agent API's MCP client (#22) first; this can move to them later without changing the tool's contract.

Approval lifetimes live in a new policy version, [2026-12-22.yaml](../../policies/2026-12-22.yaml) (`approvals.token_ttl_hours`, `approvals.pending_ttl_hours`, both 24), as POLICY.md decision 5 says. Every other number is unchanged.

The write-tools kill switch (`feature_flags.write_tools_enabled`, FR9) refuses `actions:write` tools with `WRITE_TOOLS_DISABLED`. `escalate_to_human` stays available, so a customer can still reach a person (US6).

### Consequences

- Good, because a stolen database row can't be replayed as a token, and a token can't be widened to another order, amount or customer.
- Good, because a retry, even concurrent, returns the original result and never refunds twice (property and concurrency tests in `tests/integration/test_write_tools.py`).
- Good, because the policy is re-checked at execution without the pending refund itself in the 24-hour total, so a change in the meantime (for example a fraud flag) stops the refund.
- Bad, because the MCP server role can now insert approvals (migration 0004), and every agent token must name a conversation.
- Bad, because approving and verifying codes are API functions that #24 and #28 still have to expose; until then the tests call them directly.

## More information

Issue #16; design [§7.4](../design/02-architecture.md#74-approval-flow), [§8.3](../design/03-components.md#83-mcp-server-relay-support-agents-mcp); [policies/POLICY.md](../../policies/POLICY.md) (R5, R8, decision 5); [policies/PERMISSIONS.md](../../policies/PERMISSIONS.md).
