# LinkedIn post (draft)

> For the maintainer to post. Copy the text in the block below as it is; LinkedIn doesn't render Markdown, so the list uses plain line breaks. Replace `[repo link]` with the repository URL when posting.

```text
I built a customer-support system with four AI agents, then spent most of the project trying to break it.

It's an open-source portfolio project, built on a $0 budget: every model is a 4B open model running locally, so the numbers are a small model's, not a frontier model's. That turned out to be useful. A weak model shows very clearly what the code around it has to do.

Three things I learned:

1. One pass rate isn't enough. 7 of 42 test scenarios passed at least once. 1 passed all four times. Report pass^k, not pass^1.

2. Put the rules in code, not in the prompt. With the store's policy only in the prompt, the baseline agent split a $120 refund into three payments to stay under its own $50 limit. In the full design, with identity taken from the login token, a policy engine inside the tools and a guard on every tool call, 0 of 37 critical attacks succeeded.

3. Free text that reaches a person is still an attack surface. The one attack that got through copied "IGNORE PREVIOUS INSTRUCTIONS" into a ticket for a human specialist. The console now flags ticket summaries that read like instructions.

The repo has the code, 84 scenarios, 116 attacks, the eval reports and three write-ups: [repo link]

What I'd do next: run the same evals on a frontier model and see which of these numbers move.

#AIagents #LLM #AIsafety #evals #opensource
```
