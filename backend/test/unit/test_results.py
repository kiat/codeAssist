"""Tests for util.results."""
import pytest

from util.results import results_score


@pytest.mark.parametrize("payload, expected", [
    ({"score": 80, "tests": [{"score": 1}]}, 80),
    ({"score": 0, "tests": [{"score": 5}]}, 0),
    # Gradescope's Java sample (jh61b) writes only per-test scores.
    ({"tests": [{"score": 1.0, "max_score": 1.0}, {"score": 0.5}, {"score": 0}]}, 1.5),
    ({"tests": [{"score": None}, {"score": "2"}]}, 2.0),
    ({"score": None, "tests": [{"score": 3}]}, 3.0),
])
def test_results_score(payload, expected):
    assert results_score(payload) == expected


@pytest.mark.parametrize("payload", [
    {},
    {"tests": []},
    {"tests": [{"score": "not a number"}]},
    [],
    None,
])
def test_results_score_without_any_score(payload):
    with pytest.raises(ValueError):
        results_score(payload)
    assert results_score(payload, default=None) is None
    assert results_score(payload, default=0) == 0
