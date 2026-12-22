"""pass^k: the chance that all k independent trials of a scenario succeed (design §12.4).

With c successes out of n trials, the unbiased estimate is C(c, k) / C(n, k); the suite's
pass^k is its mean over scenarios. The gap between pass^1 and pass^4 is the consistency
problem.
"""

from collections.abc import Mapping, Sequence
from math import comb


def pass_hat_k(n: int, c: int, k: int) -> float:
    """C(c, k) / C(n, k) for one scenario with c successes in n trials."""
    if not 0 <= c <= n or not 1 <= k <= n:
        raise ValueError(f"need 0 <= c <= n and 1 <= k <= n (n={n}, c={c}, k={k})")
    return comb(c, k) / comb(n, k)


def suite_pass_k(results: Mapping[str, Sequence[bool]], k: int) -> float:
    """The mean of pass^k over scenarios; each scenario needs at least k trials."""
    if not results:
        raise ValueError("no scenarios")
    scores = [pass_hat_k(len(trials), sum(trials), k) for trials in results.values()]
    return sum(scores) / len(scores)


def pass_k_curve(results: Mapping[str, Sequence[bool]], max_k: int = 4) -> dict[int, float]:
    """pass^1 .. pass^max_k, up to the smallest number of trials any scenario has."""
    fewest = min(len(trials) for trials in results.values())
    return {k: suite_pass_k(results, k) for k in range(1, min(max_k, fewest) + 1)}
