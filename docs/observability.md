# Observability: traces and logs

Every conversation turn is one OpenTelemetry trace, exported over OTLP to [Langfuse](https://langfuse.com) (#44, design §8.9 and §13). Spans use the [GenAI semantic conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/) where they fit, plus `relay.*` attributes for the parts that are specific to this app. Logs are one JSON object per line, carrying the trace and span IDs.

Tracing is off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. The agent API (`make api`) and the eval runner (`make eval-agent`) turn it on at start and send any queued spans before they exit.

## What a turn looks like

The screenshots come from the local Langfuse below. The first two are the damaged-lamp refund from the API's integration test, with scripted models (so costs are $0 and there are no model-call spans); the third is a scenario run end to end on the local model.

The first turn: the input guard, the Router's decision and handoff, Support's tool calls, the handoff guard and the confirmation card, with the turn's cost per agent and budget use on the right.

![The first turn of a damaged-lamp refund: guard input, invoke_agent router, handoff router to support, invoke_agent support with get_order and check_refund_eligibility, node handoff with its guard, and the turn's metadata](images/trace-turn.png)

The specialist's approval: `approval.decision` records how long the approval waited, and the conversation turn it resumes runs the Actions agent's refund.

![The approval decision for the same refund: approval.decision with its wait in seconds, the resumed turn, invoke_agent actions and request_refund](images/trace-approval.png)

A refund on a fraud-flagged account, run on the local model (`qwen3:4b-instruct`, $0). The small model skips the eligibility check, so the handoff guard sends its request back (`no_eligibility_check`) and the tool guard blocks a repeated `get_order`; the Escalation agent then opens a ticket. Each `chat` span is one model call with its tokens.

![A fraud-flagged refund on the local model: invoke_agent router, support twice and escalation, chat spans with token counts, the rejected handoff and escalate_to_human](images/trace-escalation.png)

| Span | Type in Langfuse | What it records |
| --- | --- | --- |
| `conversation.turn` | chain (root) | Session = conversation ID; agents that ran; whether the turn asked for a confirmation or escalated; reply length; cost of the turn and of the conversation; cost and tokens per agent; handoffs and tool calls against their limits |
| `node intake`, `node handoff`, `node finish`, `node human_approval` | chain | The graph step and where it sent the turn next (`relay.next`) |
| `invoke_agent router`, `support`, `actions`, `escalation` | agent | The agent's run and where it sent the turn next; the Router's span is its routing decision |
| `chat [model]` | generation | One model call: provider, role, requested and served model, finish reasons, input, output and cache-read tokens, cost in USD |
| `[tool name]` (span name `execute_tool [tool]`) | tool | Tool name, result code, error flag, whether a guard blocked it, and the **names** of its arguments (never their values) |
| `handoff [from] -> [to]` | span | The contract (`RouteDecision`, `ActionRequest`, `ActionResult`, ...), its validated payload, and whether it was accepted or rejected with which code |
| `guard input`, `guard handoff`, `guard output` | guardrail | The decision: block code, PII kinds found, injection score, risk flags, rejection code, output issues and whether the reply was rewritten |
| `approval.decision` | chain | Approval ID, approved or rejected, and how long the approval waited (`relay.approval.wait_seconds`); the resumed turn is its child |

Two events mark the approval path: `approval.requested` on the turn that holds an action, and `approval.resumed` on the turn the decision wakes up.

The FastAPI and MCP SDK libraries add their own spans once tracing is on: one per HTTP request (method, route, path, status) and one per MCP request (method and tool name). Neither records headers, bodies, client addresses or tool arguments.

## Cost per agent and per conversation

`conversation.turn` carries `relay.cost_by_agent.[role]` and `relay.tokens_by_agent.[role]` for the turn, and `relay.conversation.cost_usd` for the conversation so far. Each `chat` span carries `gen_ai.usage.cost`, which Langfuse shows as the call's cost. Prices come from `config/pricing.yaml`, so local-model traces show $0.

## What is never recorded

Traces are built to hold IDs, codes, counts and amounts, not what people wrote:

- no customer message or agent reply text: only lengths, and the kinds of PII the input guard found;
- no tool argument values and no tool results: only argument names and the result code;
- no customer ID: the session is the conversation ID;
- no approval tokens, one-time codes, session tokens or API keys.

`observability/redaction.py` is a second layer behind that. The span exporter and the JSON log formatter both pass every attribute, event and message through it before anything leaves the process:

- keys that name a secret (`approval_token`, `password`, `authorization`, `*_token`, `*_secret`, ...) are replaced by `[REDACTED]` at any depth;
- in text, JWTs, bearer tokens, API keys and long opaque tokens become `[SECRET]`, and emails, card numbers, phone numbers and 6-digit one-time codes become `[EMAIL]`, `[CARD]`, `[PHONE]` and `[CODE]`;
- references such as `HP-10101`, `RF-100001` and `CV-504932331187`, amounts and model names stay readable.

`tests/unit/test_tracing.py` runs a whole conversation with an email, a phone number, a one-time code and an approval token in it, and checks that none of them appears in any exported span name, attribute or event.

## Logs

Every log line is a JSON object with `ts`, `level`, `logger`, `message`, `request_id`, `trace_id` and `span_id` (the IDs of the span the line was written in, if any), plus any `extra` fields. Message and fields are redacted the same way as spans. In AWS the lines go to CloudWatch Logs as they are, and a trace ID from Langfuse finds its log lines with a Logs Insights query:

```text
fields @timestamp, level, logger, message
| filter trace_id = "[trace id from Langfuse]"
| sort @timestamp asc
```

## Run Langfuse locally

`docker-compose.langfuse.yml` runs Langfuse 4.105.0 with its own Postgres, ClickHouse, Redis and MinIO. Only the web UI is published, on `127.0.0.1:3200` (the web app uses 3000 and `make e2e` 3100), and Langfuse's usage telemetry is off. It needs about 4 GB of free memory.

1. Start it and wait until it's healthy:

   ```bash
   make langfuse-up
   ```

2. Point the app at it in `.env`. The project, key pair and login are created on first start, and are fixed local-only values:

   ```bash
   OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:3200/api/public/otel
   LANGFUSE_PUBLIC_KEY=pk-lf-relay-local
   LANGFUSE_SECRET_KEY=sk-lf-relay-local
   ```

3. Run the API or an eval, then open <http://localhost:3200> and sign in as `admin@example.com` with the password `relay-local-only`. Traces are under **Tracing**; a conversation's turns are grouped under **Sessions**.
4. Stop it with `make langfuse-down`. To delete its stored traces too, run `docker compose -f docker-compose.langfuse.yml down -v`.

These values are for a Langfuse that only this machine can reach. For a shared or hosted Langfuse, use its endpoint and a project key pair from its settings, kept in a secrets store, never in the repository.
