"""FU3: p-values and Holm-Bonferroni."""
import math

import pytest

import simulate


def test_holm_known_family():
    # sorted: d .005 <= .05/4 ok; a .01 <= .05/3 ok; c .03 > .05/2 -> stop (b .04 not tested further)
    p = {"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.005}
    assert simulate.holm(p) == {"a": True, "b": False, "c": False, "d": True}


def test_holm_all_and_none():
    assert simulate.holm({"x": 0.001, "y": 0.002, "z": 0.003}) == {"x": True, "y": True, "z": True}
    assert simulate.holm({"x": 0.2, "y": 0.001}) == {"x": False, "y": True}
    assert simulate.holm({"x": 0.06}) == {"x": False}


def test_holm_is_stricter_than_uncorrected():
    p = {"a": 0.02, "b": 0.03, "c": 0.04}          # all < .05 uncorrected, none survive Holm (.02 > .05/3)
    assert simulate.holm(p) == {"a": False, "b": False, "c": False}


def test_p_value_matches_ci_rule():
    # a sample whose mean is exactly 1.96 standard errors from 0 (the 95% CI just touches 0) gets the p of z = 1.96,
    # i.e. 2 (1 - Phi(1.96)) = 0.0499958 (1.96 is the rounded 97.5% quantile, so not exactly 0.05)
    d = [1.0, -1.0] * 25
    n = len(d)
    shift = 1.96 * (sum(x ** 2 for x in d) / (n - 1)) ** 0.5 / math.sqrt(n)
    assert simulate.p_value([x + shift for x in d]) == pytest.approx(math.erfc(1.96 / math.sqrt(2)), rel=1e-9)
    assert math.erfc(1.96 / math.sqrt(2)) == pytest.approx(0.05, abs=1e-5)
    assert simulate.p_value([0.0] * 10) == 1.0
    assert simulate.p_value([2.0] * 10) == 0.0
