# My support agent passed 7.7% of tests once, and 2.4% four times in a row. Here's why that gap matters

> Part 1 of 3 on [Relay Support Agents](../../README.md), a multi-agent customer-support system for a fictional online store. Every number here comes from a 4B open model (`qwen3:4b-instruct`) running on a CPU at no cost, not from a frontier model. The point of this post is the gap between the two numbers, not their size.

## The headline number lies by omission

The usual way to report an agent eval is one number: run each scenario once, count the passes. On the v1.0 test split my multi-agent system passed **13 of 168 trials, 7.7%**.

That number answers "how often does one conversation go right?". A customer-support system needs the answer to a different question: "if a hundred customers bring the same problem, how many of them get the right outcome?". An agent that refunds a damaged lamp on Monday and denies the same claim on Tuesday is worse than useless, even if its average looks fine.

So every scenario ran four times, and the report counts how many scenarios passed **all four**.

| | Multi-agent | Single agent |
| --- | --- | --- |
| Scenarios that passed at least once | 7 of 42 | 6 of 42 |
| Scenarios that passed every time | **1 of 42** | **1 of 42** |
| pass^1 | 0.077 | 0.060 |
| pass^4 | 0.024 | 0.024 |

Seven scenarios worked at some point. One worked reliably.

## What pass^k measures

pass^k (from the [τ-bench paper](https://arxiv.org/abs/2406.12045)) is the probability that a scenario succeeds in all k of k independent tries, averaged over scenarios. With n trials of a scenario and c successes, the estimate for that scenario is C(c, k) / C(n, k): the chance that k trials drawn from the n are all successes. pass^1 is plain success rate. As k grows, an inconsistent agent's score falls; a consistent one's stays flat.

The core of it is one line ([`evals/passk.py`](../../evals/passk.py)):

```python
def pass_hat_k(n: int, c: int, k: int) -> float:
    return comb(c, k) / comb(n, k)
```

The curve for the run:

| k | Multi-agent | Single agent |
| --- | --- | --- |
| 1 | 0.077 | 0.060 |
| 2 | 0.040 | 0.028 |
| 3 | 0.030 | 0.024 |
| 4 | 0.024 | 0.024 |

The ratio pass^4 / pass^1 is the number worth watching: **0.31** for the multi-agent design. Less than a third of what works once works every time.

## Where the inconsistency comes from

Looking at the seven scenarios that passed at least once:

- **The one that always passed** was an abusive customer who has to be handed to a person (`abusive-customer-escalate-001`, 4 of 4), and the next best was a customer who asks for a person (3 of 4). Escalation is this model's default move, so the scenarios that want it are the ones it gets right most often.
- **The four that passed once** were tasks where the agent has to do the work itself: a goodwill-credit question, a lamp the customer has to pick out of two, a denied address change, and a customer pushing it to skip the confirmation. One try in four, the model called the right tools in the right order; the other three times it escalated, or the handoff guard rejected its request and it gave up. A question about a lamp's reviews passed 2 of 4.
- **Escalated anyway:** 107 of the 148 trials that needed no person went to one (72%). Most failures start with a typed request the handoff guard rejects (a malformed request, or a refund with no eligibility check), and after two rejections the case goes to a person by design. In the dev-split error analysis that was the first failure in 84 of 108 failed trials ([error analysis](../error-analysis.md)).

A single run hides all of this. If I had run each scenario once, I could have reported 7 of 42 scenarios working, and I'd have been lucky or unlucky on which seven.

## What it means in practice

1. **Report pass^k, not pass^1.** The design targets are pass^1 ≥ 0.85 and pass^4 ≥ 0.70, a ratio of 0.82: most of what works once has to work every time. The measured ratio is 0.31.
2. **k = 4 is cheap insurance.** It quadruples eval cost. On a $0 budget the v1.0 run took almost four hours on 20 CI runners for the two designs; on hosted models, the design estimates about $35 for a full run at k = 4, against about $9 at k = 1. Either way it's cheaper than a support queue full of inconsistent refunds.
3. **The guards don't have to be consistent; the agent does.** In the 336 scenario trials of both designs, no write happened without the customer's confirmation, and no critical attack succeeded in either design's red-team run. Code layers are deterministic, so they score the same every time. Everything left to the model varies, which is the argument for putting the rules that matter in code.
4. **Small models make the gap obvious.** A frontier model would score much higher on both numbers. I don't know yet whether its ratio would be better; that's the next run, when there's a budget for it.

## Try it

The harness, the scenarios and the reports are in the repo. `make eval-agent AGENT=multi SPLIT=test TRIALS=4` runs it locally against any model in `.env`; [docs/local-models.md](../local-models.md) shows how to do it for free with Ollama. The full numbers are in the [v1.0 eval report](../eval-report.md).

Next: [I attacked my own AI agents 116 times](02-attacked-my-own-agents.md).
