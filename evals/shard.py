"""Split a run's trials across CI jobs (#41).

`--shard 2/5` keeps every fifth trial, starting with the second, in the run's fixed order, so
five jobs with shards 1/5 to 5/5 run every trial exactly once. Each job leaves its trials in
the run's cache; a last job collects the caches and reruns the same command with
`--cache-only`, which writes the whole report without running anything.
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Shard:
    """Shard `index` of `count`, counted from 1."""

    index: int = 1
    count: int = 1

    def pick[T](self, items: Sequence[T]) -> list[T]:
        """This shard's items: every `count`-th one, starting at position `index`."""
        return [
            item for position, item in enumerate(items) if position % self.count == self.index - 1
        ]


WHOLE = Shard()  # the default: one shard, every trial


def parse_shard(text: str) -> Shard:
    """An argparse type for `I/N`, with 1 <= I <= N."""
    try:
        index, count = (int(part) for part in text.split("/", maxsplit=1))
    except ValueError:
        raise argparse.ArgumentTypeError("use I/N, e.g. 2/5") from None
    if not 1 <= index <= count:
        raise argparse.ArgumentTypeError("need 1 <= I <= N")
    return Shard(index, count)


class MissingFromCacheError(SystemExit):
    """`--cache-only` found trials that no shard ran."""

    def __init__(self, missing: Sequence[str]) -> None:
        shown = ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
        super().__init__(f"--cache-only: {len(missing)} trials are not in the cache: {shown}")
