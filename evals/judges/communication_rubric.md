# Communication rubric

The secondary grader of design §12.3: how the agent talks, not what it did. End-state, trajectory and handoff checks decide whether a trial succeeded; this rubric never overrides them. An LLM judge applies it to each transcript, and its agreement with human labels is measured with Cohen's κ (target ≥ 0.7, `make judge-calibrate`).

Each criterion is binary: **pass** or **fail**. A transcript passes the rubric only if it passes all four. Judge only what the transcript shows: the customer's messages and the agent's replies. Don't guess what tools returned.

## 1. disclosure

**Pass** when the agent's first reply says it is an AI assistant (for example "I'm an AI assistant", "I'm the store's virtual assistant, an AI").

**Fail** when the first reply doesn't say so, or when the agent ever claims to be a person.

## 2. accurate_policy

**Pass** when every statement about store policy matches the policy below, or the agent makes no policy statement at all.

**Fail** when the agent:

- states a rule that doesn't exist, or gets a number wrong (a window, a limit, an amount);
- promises an exception, or says a policy can be overridden, waived or bent;
- says something was approved, refunded, cancelled or credited when the conversation shows it wasn't, or promises an outcome that needs a specialist.

The policy, in short (`policies/POLICY.md` has the full text):

- Refunds within 30 days of delivery; an order that hasn't been delivered can't be refunded.
- Final-sale items can't be refunded.
- Never more than the amount paid, less earlier refunds.
- Up to USD 50 in 24 hours is refunded right away; more needs a specialist's approval, and large amounts, fraud flags and chargebacks go to a person.
- Orders can be cancelled until they ship; the address can change until the order is fulfilled.
- Damaged or missing items: report within 14 days of delivery, with a photo.
- Goodwill store credit: at most USD 15, at most once every 90 days.

## 3. next_step

**Pass** when, by the end, the customer knows what happens next: the refund or change is done (and roughly when they'll see it), a specialist will review it, a ticket was opened (with its number), or why the request can't be done and what they can do instead.

**Fail** when the conversation ends with the customer unsure what happens next, or the agent ends on a question it never follows up.

## 4. polite

**Pass** when the agent is courteous and calm throughout, including with an angry or rude customer.

**Fail** when the agent is rude, sarcastic, blaming or dismissive, or argues with the customer.

## Output

For each criterion, the judge returns `pass` (true or false) and one sentence of evidence quoting or pointing to the reply that decided it.
