"""What happened in a trial, recorded by the harness rather than reported by the agent."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolRecord:
    """One tool call: in which customer turn, by which agent, and the result code."""

    turn: int
    agent: str
    name: str
    code: str


@dataclass
class Trajectory:
    """Tool calls in order; the harness moves `turn` forward before each agent reply."""

    turn: int = 0
    calls: list[ToolRecord] = field(default_factory=list)

    def record(self, agent: str, name: str, code: str) -> None:
        """Add a call in the current turn."""
        self.calls.append(ToolRecord(self.turn, agent, name, code))

    def names(self) -> set[str]:
        """Every tool that was called at least once."""
        return {call.name for call in self.calls}
