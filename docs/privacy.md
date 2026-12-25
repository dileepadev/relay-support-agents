# Privacy

All data in this project is synthetic: invented names, `example.com` emails and fictional 555-01xx phone numbers. The system still treats it as if it were real personal data ([design §15](design/07-security-and-privacy.md#15-privacy-and-compliance)).

This page covers what the code does today: the data-subject endpoints and the retention job (#46). The data classification, provider terms and regulatory notes come with #50.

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
| Audit log | 1 year | Older rows are deleted. The hash of the last deleted row is kept in `audit_anchor`, and verification starts from it, so `make verify-audit` still passes. The newest row is never deleted. |

Run the job once a day as the owner role (`MIGRATION_DATABASE_URL`), because the app roles can't delete audit rows:

```bash
make retention
```

It is safe to run again at any time. Locally you run it yourself; in AWS a schedule runs it (#47).

## Verify it

```bash
make verify-audit          # the audit chain, from its anchor
uv run pytest tests/integration/test_privacy.py   # needs TEST_DATABASE_URL
```
