"""Tests for the pure EV plan quantiser (invented numbers)."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.execution.ev_quantise import (
    quantise_ev_plan,
)

H = 0.25


def _q(plan, dep=None, lo=1.4, hi=7.0):
    return quantise_ev_plan(plan, lo, hi, len(plan) if dep is None else dep, H)


def test_quantise_moves_to_earlier_neighbour():
    plan, short = _q([3.0, 0.3, 0.0])
    assert plan == (3.3, 0.0, 0.0)
    assert short == 0.0


def test_quantise_falls_back_to_later_neighbour():
    plan, short = _q([7.0, 0.3, 3.0])
    assert plan == (7.0, 0.0, pytest.approx(3.3))
    assert short == 0.0


def test_quantise_splits_across_both():
    plan, short = _q([6.9, 0.3, 3.0])
    assert plan[0] == pytest.approx(7.0)
    assert plan[2] == pytest.approx(3.2)
    assert short == 0.0


def test_quantise_reports_shortfall():
    plan, short = _q([0.0, 0.3, 0.0])
    assert plan == (0.0, 0.0, 0.0)
    assert short == pytest.approx(0.3 * H)
    plan, short = _q([7.0, 0.3, 7.0])
    assert plan == (7.0, 0.0, 7.0)
    assert short == pytest.approx(0.3 * H)


def test_quantise_never_crosses_departure():
    plan, short = _q([0.0, 3.0, 0.3, 3.0], dep=3)
    assert plan == (0.0, 3.3, 0.0, 0.0)
    assert short == pytest.approx(3.0 * H)
    plan, short = _q([0.3, 3.0], dep=1)
    assert plan == (0.0, 0.0)
    assert short == pytest.approx(3.3 * H)


def test_quantise_zeroes_after_departure():
    plan, short = _q([3.0, 3.0, 2.0, 0.5], dep=2)
    assert plan == (3.0, 3.0, 0.0, 0.0)
    assert short == pytest.approx(2.5 * H)


def test_quantise_conserves_energy():
    src = [3.0, 0.3, 2.0, 0.5, 0.0, 0.2, 7.0, 0.9]
    plan, short = _q(src, dep=7)
    assert math.isclose(sum(plan) * H + short, sum(src) * H, abs_tol=1e-9)
    assert all(p == 0.0 or p >= 1.4 for p in plan)


def test_quantise_leaves_valid_steps():
    src = [0.0, 1.4, 5.0, 8.0, 0.0]
    assert _q(src) == (tuple(src), 0.0)


@pytest.mark.parametrize(
    "args",
    [
        ([1.0], 0.0, 7.0, 1, H),
        ([1.0], 1.4, 1.0, 1, H),
        ([1.0], 1.4, 7.0, 1, 0.0),
        ([-1.0], 1.4, 7.0, 1, H),
        ([float("nan")], 1.4, 7.0, 1, H),
        ([float("inf")], 1.4, 7.0, 1, H),
        ([1.0], 1.4, 7.0, -1, H),
        ([1.0], 1.4, 7.0, 1.0, H),
    ],
)
def test_quantise_rejects_bad_input(args):
    with pytest.raises(ValueError, match=r"must|need"):
        quantise_ev_plan(*args)
