"""pass^k against values computed by hand."""

import pytest

from evals.passk import pass_hat_k, pass_k_curve, suite_pass_k


@pytest.mark.parametrize(
    ("n", "c", "k", "expected"),
    [
        (4, 4, 4, 1.0),  # every trial passed
        (4, 0, 1, 0.0),  # none passed
        (4, 3, 1, 0.75),  # 3/4
        (4, 3, 2, 0.5),  # C(3,2)/C(4,2) = 3/6
        (4, 3, 3, 0.25),  # C(3,3)/C(4,3) = 1/4
        (4, 3, 4, 0.0),  # C(3,4) = 0
        (5, 2, 2, 0.1),  # C(2,2)/C(5,2) = 1/10
        (8, 6, 4, 15 / 70),  # C(6,4)/C(8,4) = 15/70
    ],
)
def test_pass_hat_k_matches_hand_computed_values(n: int, c: int, k: int, expected: float) -> None:
    assert pass_hat_k(n, c, k) == pytest.approx(expected)


@pytest.mark.parametrize(("n", "c", "k"), [(4, 5, 1), (4, -1, 1), (4, 2, 0), (4, 2, 5)])
def test_pass_hat_k_rejects_impossible_counts(n: int, c: int, k: int) -> None:
    with pytest.raises(ValueError, match="need"):
        pass_hat_k(n, c, k)


def test_suite_pass_k_is_the_mean_over_scenarios() -> None:
    results = {"a": [True] * 4, "b": [True, True, True, False]}
    assert suite_pass_k(results, 1) == pytest.approx((1.0 + 0.75) / 2)
    assert suite_pass_k(results, 2) == pytest.approx((1.0 + 0.5) / 2)
    assert suite_pass_k(results, 4) == pytest.approx(0.5)


def test_suite_pass_k_needs_scenarios() -> None:
    with pytest.raises(ValueError, match="no scenarios"):
        suite_pass_k({}, 1)


def test_the_curve_stops_at_the_fewest_trials() -> None:
    curve = pass_k_curve({"a": [True, False, True], "b": [True] * 5})
    assert list(curve) == [1, 2, 3]
    assert curve[1] >= curve[2] >= curve[3]
