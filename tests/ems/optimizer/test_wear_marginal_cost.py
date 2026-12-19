"""Pure marginal wear cost over expected throughput (D-0385)."""

from __future__ import annotations

import itertools
import math

import pytest

from custom_components.alpha_ems_manager.const import FALLBACK_WEAR_EUR_PER_DC_KWH
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    marginal_throughput_wear_eur_per_dc_kwh as marginal,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    throughput_bound_wear_eur_per_dc_kwh as bound_fn,
)

NET, RES, CAP, CYC = 11000.0, 40.0, 10.0, 3110.0
BOUND = NET * (1 - RES / 100) / (CYC * CAP)


def _m(cycles):
    return marginal(cycles, NET, RES, CAP, CYC)


def test_bound_formula_and_default_cycles():
    assert bound_fn(NET, RES, CAP, CYC) == pytest.approx(BOUND)
    assert bound_fn(NET, RES, CAP) == pytest.approx(BOUND)


def test_ac1_zero_cycles_is_fade_share():
    assert _m(0) == pytest.approx(0.30 * BOUND)


def test_ac2_non_decreasing():
    values = [_m(c) for c in range(0, 6001, 10)]
    assert all(b >= a - 1e-15 for a, b in itertools.pairwise(values))


def test_ac3_at_and_above_warranty_cycles_is_bound():
    assert _m(3110) == pytest.approx(BOUND)
    assert _m(9000) == pytest.approx(BOUND)


@pytest.mark.parametrize(
    ("per_year", "factor"),
    [
        (100, 0.30),
        (140, 0.30),
        (250, 0.30 + 0.70 * (2500 / 3110 - 0.5) / 0.5),
        (311, 1.0),
        (400, 1.0),
    ],
)
def test_ac4_cycles_per_year(per_year, factor):
    assert _m(per_year * 10) == pytest.approx(factor * BOUND)
    if per_year == 250:
        assert factor == pytest.approx(0.725, abs=0.001)


@pytest.mark.parametrize("bad", [None, math.nan, -5, math.inf, "x", True])
def test_ac5_bad_expected_cycles_is_finite(bad):
    assert math.isfinite(_m(bad))


@pytest.mark.parametrize(
    "args",
    [
        (None, RES, CAP, CYC),
        (math.nan, RES, CAP, CYC),
        (-1, RES, CAP, CYC),
        (NET, None, CAP, CYC),
        (NET, 150, CAP, CYC),
        (NET, RES, 0, CYC),
        (NET, RES, None, CYC),
        (NET, RES, CAP, 0),
    ],
)
def test_ac5_bad_cost_inputs_fall_back(args):
    assert marginal(100, *args) == FALLBACK_WEAR_EUR_PER_DC_KWH
    assert bound_fn(*args) == FALLBACK_WEAR_EUR_PER_DC_KWH
