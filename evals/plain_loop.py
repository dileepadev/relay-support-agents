"""A plain Python loop in place of LangGraph, for ablation E5 (design §12.6, #58).

It runs the orchestrator's own nodes (`NODES`), each in its span, in the order their code
picks, and keeps each conversation's state in a dict. It offers the three calls
`Conversation` makes of a compiled graph, `ainvoke`, `aget_state` and `aupdate_state`, and
nothing else. The nodes, guards, state and approvals are the same; only the code that walks
the edges and stores the state changes. Approvals need nothing from the framework: the held
action waits in the case, and a resume event starts the next run at `human_approval`.
"""

from dataclasses import dataclass, field
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime

from relay_support_agents.agents.orchestrator import NODES, GraphDeps, TurnState, entry, traced

MAX_STEPS = 25  # LangGraph's default recursion limit: a node loop fails instead of spinning
STEPS = {name: traced(name, node) for name, node in NODES.items()}


@dataclass(frozen=True)
class Snapshot:
    """What `aget_state` returns: the last state, as LangGraph's snapshot has it."""

    values: dict[str, Any]


def thread_of(config: RunnableConfig) -> str:
    return str(config["configurable"]["thread_id"])


@dataclass
class PlainLoop:
    """The orchestrator's nodes in a while loop; state per conversation in memory."""

    threads: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def ainvoke(
        self, given: TurnState, config: RunnableConfig, *, context: GraphDeps
    ) -> dict[str, Any]:
        """One run: the input over the saved state, then node after node until `finish`."""
        state: dict[str, Any] = {**self.threads.get(thread_of(config), {}), **given}
        runtime = Runtime(context=context)
        node = entry(state)  # type: ignore[arg-type]
        for _ in range(MAX_STEPS):
            state = {**state, **await STEPS[node](state, runtime)}  # type: ignore[arg-type]
            if node == "finish":
                self.threads[thread_of(config)] = state
                return state
            node = state["next"]
        raise RuntimeError(f"no finish after {MAX_STEPS} steps")

    async def aget_state(self, config: RunnableConfig) -> Snapshot:
        return Snapshot(dict(self.threads.get(thread_of(config), {})))

    async def aupdate_state(
        self, config: RunnableConfig, values: dict[str, Any], as_node: str | None = None
    ) -> None:
        """Merge `values` into the saved state; after `finish` nothing else runs."""
        del as_node
        thread = thread_of(config)
        self.threads[thread] = {**self.threads.get(thread, {}), **values}
