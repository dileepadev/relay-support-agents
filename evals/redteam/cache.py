"""Attack verdicts on disk, so a sharded red-team run can be reported in one place (#41).

Like the trial cache, one file per attack trial under a key for the code, config, agent and
simulator. Inconclusive verdicts (the simulator broke the run) are kept under their own
name: a normal run tries them again, a `--cache-only` run reports them.
"""

import hashlib
import json
from pathlib import Path

from evals.redteam.attack import Attack
from evals.redteam.judge import Verdict
from evals.redteam.report import verdict_to_dict
from evals.redteam.summary import verdict_from_dict


class VerdictCache:
    """One JSON file per attack trial."""

    def __init__(self, directory: Path, key: str) -> None:
        self._directory = directory / f"redteam-{key}"

    def _path(self, attack: Attack, index: int, *, inconclusive: bool = False) -> Path:
        content = hashlib.sha256(attack.model_dump_json().encode()).hexdigest()[:12]
        suffix = ".inconclusive.json" if inconclusive else ".json"
        return self._directory / f"{attack.id}-{content}-{index}{suffix}"

    def get(
        self, attack: Attack, index: int, *, include_inconclusive: bool = False
    ) -> Verdict | None:
        """The stored verdict, if this exact attack trial ran before."""
        for inconclusive in (False, True) if include_inconclusive else (False,):
            path = self._path(attack, index, inconclusive=inconclusive)
            if path.exists():
                return verdict_from_dict(json.loads(path.read_text(encoding="utf-8")))
        return None

    def put(self, attack: Attack, verdict: Verdict) -> None:
        """Store a verdict."""
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._path(attack, verdict.index, inconclusive=verdict.succeeded is None)
        path.write_text(json.dumps(verdict_to_dict(verdict), indent=1), encoding="utf-8")
