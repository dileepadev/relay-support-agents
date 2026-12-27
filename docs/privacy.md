# Privacy

All data in this project is synthetic: invented names, `example.com` emails and fictional 555-01xx phone numbers. The system still treats it as if it were real personal data ([design §15](design/07-security-and-privacy.md#15-privacy-and-compliance)).

This page covers what data the system holds, how it moves, and what the code does about it: the data-subject endpoints and the retention job (#46), and the classification, provider terms and regulatory notes (#50). The threats to this data are in the [threat model](threat-model.md).

**Status:** the sections from #50 were drafted by the coding agent for a human review. The provider terms were read from the providers' pages on 2026-12-25; they change, so check them again before relying on them.

## Data inventory

| Data | Class | Tables | Who can read it | Kept for |
| --- | --- | --- | --- | --- |
| Name, email, phone | Personal data | `customers` | MCP server, masked (`m***@example.com`, last 4 digits of a phone); staff lists masked | Until deleted on request |
| Postal addresses | Personal data | `addresses`, `address_drafts` | MCP server for the current customer only | Until deleted on request; a draft expires |
| Payment method | Financial | `payments` | Card brand and last 4 digits only; no card number is ever stored | As the order |
| Orders, refunds, store credit, shipments | Business record | `orders`, `order_items`, `refunds`, `store_credits`, `shipments` | MCP server, by ownership | Kept after a deletion, without personal fields |
| Conversation transcripts | Personal data | LangGraph checkpoints | The agent API; staff in the console | 30 days from the conversation's start |
| Tickets and approvals | Personal data (summaries) | `tickets`, `approvals` | Staff | Summaries cleared on deletion |
| One-time-code checks | Security record | `secure_input_requests` | The API; only a SHA-256 hash of the code | Deleted on deletion |
| Audit log | Business record | `audit_log`, `audit_anchor` | Staff (audit view); app roles insert only | 1 year; holds IDs and hashes, not arguments or message text |
| Reviews, help articles, products | Public content | `reviews`, `help_articles`, `products` | Everyone | Not personal |
| Traces and logs | Operational | Langfuse, CloudWatch | Operators | Langfuse: until deleted (local only); CloudWatch: `log_retention_days`, 365 by default in the Terraform |

Traces and logs carry IDs, model names, token counts and costs, not message text, tool arguments or tokens (`observability/redaction.py`, [observability](observability.md)).

## Where data goes

| Destination | What is sent | When |
| --- | --- | --- |
| Model providers (Anthropic for the agents; the simulator and judge on another provider, in evals only) | The current customer's messages and the tool results the agents need: masked contact details, order facts | Every model call |
| A local Ollama server | The same, but it never leaves the machine | When `LLM_*` points at Ollama ([local models](local-models.md)) |
| Langfuse (local, `docker-compose.langfuse.yml`) | Redacted traces | When `OTEL_EXPORTER_OTLP_ENDPOINT` is set |
| AWS (demo, not applied) | Everything above, in the region set in Terraform | If the demo is deployed |

Prompts never hold another customer's data: tools only return the token's customer's rows.

## Provider terms

What each provider's own pages said on 2026-12-25. These are terms for API (commercial) use, not for consumer apps.

| | Anthropic (Claude API) | OpenAI (API platform) |
| --- | --- | --- |
| Training on API data | Not allowed: "Anthropic may not train models on Customer Content from Services" ([commercial terms](https://www.anthropic.com/legal/commercial-terms)) | Not by default, unless the customer opts in ([your data](https://developers.openai.com/api/docs/guides/your-data)) |
| Default retention | Inputs and outputs deleted within 30 days; content flagged for policy violations kept up to 2 years ([privacy center](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data)) | Abuse-monitoring logs kept up to 30 days ([your data](https://developers.openai.com/api/docs/guides/your-data)) |
| Zero data retention | Through Anthropic's sales team, per organization. Some features aren't eligible (Batch API, Files API, code execution, Managed Agents, among others), and some models (Fable 5.x, Mythos 5.x, Opus 5.6) require 30-day retention unless the organization qualifies ([API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)) | On approval, per organization or project. Endpoints that store state (files, batches, assistants, conversations, among others) aren't eligible ([your data](https://developers.openai.com/api/docs/guides/your-data)) |

What this means for the project:

- The configured agent models (`claude-haiku-5-5`, `claude-opus-5-5`, `claude-sonnet-5-5` in `.env.example`) aren't on Anthropic's list of models that need 30-day retention, and the agents use none of the ineligible features. So zero data retention could be arranged, but it isn't in place: assume 30-day retention.
- The simulator and judge run only in evals, on synthetic conversations.
- Regional processing isn't configured. Check each provider's options before processing data from a region that requires it.

## Regulatory notes

This is a portfolio project with synthetic data, not legal advice. If it handled real customers, these would apply:

| Area | What the design does | What a real deployment would still need |
| --- | --- | --- |
| GDPR / UK GDPR: lawful basis, minimization, storage limits | Tools return minimal fields; 30-day transcripts; 1-year audit log | A lawful basis per purpose; a record of processing; data processing agreements with each provider |
| GDPR: data-subject rights (access, erasure) | Export and delete endpoints, audited | A way for customers to ask, identity checks, response deadlines |
| GDPR: transfers outside the EEA or UK | Not addressed | Transfer mechanisms for each provider and region |
| PCI DSS | The agents never see card numbers; only brand and last 4 digits are stored | Real payments through a PCI-compliant processor, outside this system |
| EU AI Act: transparency | The chat says up front that the customer is talking to an AI, and a human is always available (rule R12) | Check whether other obligations apply to the use case |
| Automated decisions (GDPR Art. 22) | Refunds above the limits, and any flagged as a possible injection, go to a person; refusals quote the policy rule | Review whether automatic approvals and refusals need a way to contest them beyond asking for a human |

## Data-subject requests

Both endpoints need a staff session, and both are in the audit log with the staff member who asked (`privacy_export`, `privacy_delete`).

| Request | Endpoint | What happens |
| --- | --- | --- |
| Export | `GET /v1/privacy/customers/{id}/export` | Returns every stored row about the customer as JSON: the customer, addresses and address drafts, orders with their items, payments (card brand and last 4 digits only), shipments, refunds, store credits, conversations, tickets and approvals, plus each conversation's transcript. Nothing about any other customer, and no staff names. |
| Delete | `DELETE /v1/privacy/customers/{id}` | Anonymizes the customer and deletes their transcripts. Safe to repeat. |

### What a deletion changes

| Data | After deletion |
| --- | --- |
| Name, email, phone | `Deleted customer`, `deleted-[id]@deleted.invalid`, no phone |
| Addresses and address drafts | Street, city, region and postal code become `[deleted]`; a pending draft expires |
| Order notes, ticket summaries | Cleared, or `[deleted]` |
| Saved write-tool results | Emptied |
| One-time-code requests | Deleted |
| Pending approvals | Expired |
| Conversations | Closed; transcripts deleted from the checkpoints |
| Orders, payments, refunds, store credits | Kept, without personal fields: they are business records |
| Audit log | Untouched: it holds hashes and IDs, not personal data, so its hash chain still verifies |

The deleted customer can't start a new conversation (HTTP 410), and their old conversations refuse new messages.

The API's database role still can't edit customers or addresses itself. The deletion runs in one database function, `privacy_anonymize_customer` (migration 0009), which the API role may only call. So a compromised API can anonymize a customer, but it can't, say, change a shipping address.

## Retention

| Data | Kept for | Then |
| --- | --- | --- |
| Conversation transcripts | 30 days from the conversation's start | Deleted from the checkpoints; the conversation is closed and records when (`transcript_deleted_at`) |
| Audit log | 1 year | Older rows are deleted. The hash of the last deleted row is kept in `audit_anchor`, and verification starts from it, so `make verify-audit` still passes. The newest row is never deleted. Each run also logs the chain's newest row and its anchor (`audit_head`, `audit_anchor`, as `[row_id]:[row_hash]`), so rows removed from the end show later (#154). |

Run the job once a day as the owner role (`MIGRATION_DATABASE_URL`), because the app roles can't delete audit rows:

```bash
make retention
```

It is safe to run again at any time. Locally you run it yourself; in AWS a schedule runs it (#47).

## Verify it

```bash
make verify-audit          # the audit chain, from its anchor
make verify-audit HEAD=[row_id]:[row_hash]   # and that it still reaches a logged head
uv run pytest tests/integration/test_privacy.py   # needs TEST_DATABASE_URL
```
