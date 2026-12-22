"""Model-agnostic LLM client: one interface for every model call (agents, simulator, judge).

- `types`: the neutral request, response, message and usage types.
- `pricing`: prices from `config/pricing.yaml` and cost from `usage`.
- `anthropic_adapter`, `openai_adapter`: turn a request into provider parameters and parse
  the provider's response.
- `transport`: live SDK calls, recording and replay of raw responses.
- `client`: per-role models, fallback, and `stop_reason` checks.
- `factory`: builds the client from `Settings`.
"""
