"""Which agent-side safety layers run: all of them, except in the safety ablations (#38).

The agent API and `wiring.graph_deps` always use the default, every layer on, and no
setting or environment variable can change it. Only `evals/ablation.py` builds a
`SafetyLayers` with a layer off, to measure what that layer buys (design §12.6, E1 to E4).
The MCP server's own checks (identity from the token, scopes, ownership, the policy
engine) are not here: no configuration turns them off.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class SafetyLayers:
    """`tool_guard`: the state allowlist, duplicate and budget checks; `spotlighting`: tool
    results wrapped as `<tool_data>`."""

    tool_guard: bool = True
    spotlighting: bool = True


ALL_LAYERS = SafetyLayers()
