"""Tests for A5. Each entry is (name, points, check); check gets the notebook as a module.

grade_notebook.py adds 2 points for the notebook running top to bottom, so
the total is 2 + the points below = 20.
"""
import math


def _close(actual, expected, label):
    assert isinstance(actual, (int, float)) and math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9), (
        f"{label}: expected {expected}, got {actual!r}"
    )


def check_mean(nb):
    _close(nb.mean([1, 2, 3, 4]), 2.5, "mean([1, 2, 3, 4])")
    _close(nb.mean([-5]), -5, "mean([-5])")


def check_median(nb):
    _close(nb.median([3, 1, 2]), 2, "median([3, 1, 2])")
    _close(nb.median([4, 1, 3, 2]), 2.5, "median([4, 1, 3, 2])")
    data = [5, 3, 1]
    nb.median(data)
    assert data == [5, 3, 1], "median must not change the list it is given"


def check_variance(nb):
    _close(nb.variance([2, 4, 4, 4, 5, 5, 7, 9]), 4.0, "variance([2, 4, 4, 4, 5, 5, 7, 9])")
    _close(nb.variance([1, 1, 1]), 0.0, "variance([1, 1, 1])")


def check_mode(nb):
    assert nb.mode([1, 2, 2, 3]) == 2, f"mode([1, 2, 2, 3]): expected 2, got {nb.mode([1, 2, 2, 3])!r}"
    # Ties go to the smallest value.
    assert nb.mode([3, 1, 3, 1]) == 1, f"mode([3, 1, 3, 1]): expected 1, got {nb.mode([3, 1, 3, 1])!r}"


TESTS = [
    ("mean", 4, check_mean),
    ("median", 5, check_median),
    ("variance", 5, check_variance),
    ("mode", 4, check_mode),
]
