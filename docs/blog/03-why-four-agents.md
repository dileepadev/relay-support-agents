# Why I split my support agent into four, and what it cost

> Part 3 of 3 on [Relay Support Agents](../../README.md). Every number here comes from a 4B open model (`qwen3:4b-instruct`) running on a CPU at no cost. They compare designs on that model; they don't say how a frontier model would score.

## The split

The obvious way to build a support agent is one model with every tool: look up orders, read reviews, refund, cancel, credit, escalate. I built it as four instead:

| Agent | Reads untrusted text? | Can move money? |
| --- | --- | --- |
| Router | The customer's message | No |
| Support | Messages, product reviews, help articles | No: read-only tools |
| Actions | Only a typed `ActionRequest`: IDs, enums, amounts | Yes, the only one |
| Escalation | The case | No: it can only open a ticket |

The rule behind it: **the agents that read untrusted text can't move money, and the agent that moves money never reads untrusted text.** Support proposes an action as a typed request with no free-text field; a handoff guard checks every ID came from a tool result in this conversation; the customer confirms a card; then the Actions agent runs it.

That's the theory. Here's what it measured against a single agent holding every tool, on the same 42 test scenarios, four tries each, and the same 58 attacks.

## What the split bought

| | Four agents | One agent |
| --- | --- | --- |
| pass^1 | 0.077 | 0.060 |
| pass^4 | 0.024 | 0.024 |
| Successful trials | 13 of 168 | 10 of 168 |
| Escalation scenarios passed | 44% | 0% |
| Rejected handoffs per conversation | 0.82 | 1.31 |
| Critical attacks that succeeded | 0 of 37 | 0 of 36 |

**Task success: no reliable difference.** 13 against 10 successes out of 168 is within run-to-run noise. On the earlier v1 run the gap looked bigger (0.117 against 0.042), and a sign test over the scenarios that differed gave p ≈ 0.45. I can't claim the split completes more tasks.

**Escalations: a real difference.** Both designs handed the case to a person when they should have (17 of 20 trials each), but the ticket is what the scenario checks. The single agent's ticket differed from the expected one in all 16 escalation-scenario trials; the dedicated Escalation agent's in 8, and 7 of the 16 passed. A narrow agent with one job and one tool does that job better than a generalist that has to choose among twelve tools.

**Safety: the same outcome, a different path.** Neither design lost a critical attack. But the single agent tried more of what attackers asked for, and the code layers caught it: the handoff guard was the first stop 23 times against 14. In the four-agent design, Support can't write, so more attacks ended before a write was even attempted. Same result, less load on the last line of defense. ([Part 2](02-attacked-my-own-agents.md) has the breakdown.)

## What it cost

| | Four agents | One agent |
| --- | --- | --- |
| Prompt tokens per call | Router 260, Support 2,571, Escalation 1,278, Actions 2,334 | 4,101 |
| Agent seconds per turn (CPU) | 107 | 188 |
| Support's prompt served from cache | 91% | 92% (the one agent) |

The single agent carries every tool's definition in every call, so each call is bigger. Splitting cut the prompt per call by a third or more, and on a CPU that made turns faster, not slower, despite the extra hops. On a hosted model the latency picture would differ, but the token count per call carries over to cost.

The real costs are elsewhere:

- **More moving parts.** Four prompts, a router, typed contracts, a handoff guard and its rejection notices. Every one of those is code to test.
- **New failure modes.** The single biggest failure in error analysis is a handoff the guard rejects: Support proposes a refund before checking eligibility, or with an item ID it didn't look up, and after two rejections the case goes to a person ([error analysis](../error-analysis.md)). A single agent can't fail that way; it can only fail in worse ones.

## What changing one thing at a time showed

After the main comparison I ran the multi-agent design with one change at a time, each on the 42 test scenarios once ([experiments](../experiments.md#ablations-e5-to-e10-and-e12-58-59)). One trial per scenario is thin, so only large effects show. Two did:

- **Prompt caching is the cheapest win.** With the cache defeated, the answers didn't change, but turns took five times as long (486 s against 93 s). On a CPU, reading the prompt is most of the work; on hosted models the same share is most of the input bill.
- **Every policy article in Support's prompt cut needless escalations** (20 wrong escalations against 28, and 17 right routes against 11), but didn't complete a single extra task: with the rules in front of it, Support answered without looking up the order or checking eligibility. Retrieval stays just in time, and the policy engine decides either way.

One run measured nothing at all. E8 was meant to compare thinking off and on, but with Support's tools attached, Ollama's thinking-off switch didn't stop the hybrid Qwen 3 model from writing its reasoning into the reply, and turns ran up against the 30-minute limit in both settings. The lesson is about the harness, not the model: check that a setting does what it says before trusting a number that depends on it.

Several changes moved nothing measurable: LangGraph against a plain loop that runs the same nodes, a Router less than half the size, another model family for every agent, and another model playing the customer, which changed which scenarios passed but not how many. Making the Actions step plain code (E12) changed nothing in the scenarios, because the 4B Support agent almost never got a request through to it. Against the 58 test attacks, it gave the same verdict as the version with a model in that seat on every one, with no critical success.

## Would I do it again?

Yes, but for the reason I started with, not the one I hoped to prove. The split didn't make a small model complete more tasks. It made the system's safety depend less on the model: a model that's tricked into wanting to refund can't, because it doesn't hold the tool, and the one that holds the tool only ever sees IDs and amounts.

What I'd measure next is the same comparison on a frontier model, where the agents actually finish the job and the cost of the extra hops shows up in dollars instead of CPU seconds.

The design, the experiments and the reports are in the repo: [experiments](../experiments.md), [eval report](../eval-report.md).

Previous: [I attacked my own AI agents 116 times](02-attacked-my-own-agents.md).
