# Load test

A [k6](https://grafana.com/docs/k6/) load test of the agent API with a mocked model (#54, [design §19](design/08-testing-repo-ci.md#19-testing-strategy)). It measures our own servers and database, not a model provider, and costs nothing.

## What one conversation does

Each k6 virtual user (VU) repeats this, with 1 to 3 s of reading time in between:

1. Start a conversation as a demo persona (`POST /v1/conversations`, alternating C-101 and C-104).
2. Send one message (`POST /v1/conversations/{id}/messages`) and read the SSE stream to its end. The Router routes it, Support makes two MCP tool calls (`get_order`, `check_refund_eligibility`), and the turn ends with a confirmation card.

The model is played from the demo scripts (`LLM_MODE=scripted`), so a model call takes no time. The graph, guards, MCP server, policy engine, checkpointer and database are all real. No card is confirmed, so nothing is written to the store.

A turn counts as failed unless it answers 200, shows the card, ends with `done` and has no `error` event.

## Results

Run on 2026-12-25 on one laptop: Intel Core i7-8550U (4 cores, 8 threads), 14 GB of memory, PostgreSQL 16 in Docker. One API process and one MCP process, as `make load-test` starts them. These are local numbers, not a staging environment: there is no AWS deployment at $0 (#47).

**100 concurrent conversations for 2 minutes:**

| Measure | Result |
| --- | --- |
| Conversations (one turn each) | 992 |
| Failed turns | 0.00% |
| Turn latency p50 / p95 | 10.70 s / 11.60 s |
| Turn time to first byte p50 / p95 | 0.33 s / 0.66 s |
| Start latency p50 / p95 | 388 ms / 931 ms |
| Throughput | 7.8 turns/s (15.6 HTTP requests/s) |
| API CPU avg / peak (% of one core) | 145.5 / 291.5 |
| API memory peak | 514 MB |
| MCP CPU avg / peak (% of one core) | 60.7 / 253.3 |
| MCP memory peak | 103 MB |
| Postgres connections peak | 78 |

**How latency grows with load:**

| Concurrent conversations | Duration | Turns | Turn p50 / p95 | Throughput | Failed |
| --- | --- | --- | --- | --- | --- |
| 5 | 15 s | 31 | 0.26 s / 0.52 s | 1.8 turns/s | 0% |
| 25 | 1 min | 443 | 1.37 s / 2.62 s | 7.0 turns/s | 0% |
| 100 | 2 min | 992 | 10.70 s / 11.60 s | 7.8 turns/s | 0% |

## What it shows

- **Nothing broke at 100 concurrent conversations:** no failed turns, no HTTP errors, and the database stayed under 80 connections.
- **One API process tops out at about 8 turns per second on this laptop.** Past that, turns queue: at 100 concurrent conversations a turn takes about 11 s, almost all of it waiting, while the first byte still arrives in a third of a second.
- **The API process is the limit, and it is CPU-bound** (about 1.5 cores on average). The MCP server used well under half of that.
- **With a real model, model calls dominate a turn** (several seconds each), so the same process can hold many more open conversations before it queues. The provider's rate limits come first ([design §16.2](design/06-operations-and-cost.md#162-capacity-math)).
- **To go further, run more API processes.** The API keeps no conversation state in memory (it is in the Postgres checkpointer), so tasks can be added behind the load balancer ([design §16.3](design/06-operations-and-cost.md#163-architecture-changes-by-tier)). The chaos test for an API restart (#55) shows a conversation carries on in another instance.

## Run it

Locally, with the database from `make up` and the local login users' passwords set (`LOCAL_API_DB_PASSWORD`, `LOCAL_MCP_DB_PASSWORD`, as for `make e2e`):

```bash
make load-test                                   # 100 conversations for 2 minutes
make load-test LOAD_VUS=25 LOAD_DURATION=1m      # a lighter run
```

It reseeds the database, starts the MCP server on port 8201 and the API on port 8200 in scripted mode, runs `tests/load/conversations.js` in the pinned `grafana/k6:2.4.0` image (or a local `k6`), and samples CPU, memory and database connections every second. The results go to `tests/load/results/` (not committed): `summary.json` from k6, `resources.json`, and `summary.md` with the table above.

Sampling reads `/proc`, so the runner needs Linux.
