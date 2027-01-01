"""Unit tests for cap_estimated_prices (pure helper)."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.forecast.estimated_cap import (
    cap_estimated_prices,
)

DAY = 96


def _series(pub, est):
    return list(pub) + list(est)


def test_published_unchanged_and_estimate_capped():
    pub = [0.10 + 0.001 * i for i in range(DAY)]
    est = [p + 0.05 for p in pub]
    out, n = cap_estimated_prices(_series(pub, est), DAY)
    assert out[:DAY] == pub
    assert out[DAY:] == pub
    assert n == DAY


def test_below_reference_stays_and_counts_only_lowered():
    pub = [0.20] * DAY
    est = [0.10 if i % 2 else 0.30 for i in range(DAY)]
    out, n = cap_estimated_prices(_series(pub, est), DAY)
    assert out[DAY:] == [0.10 if i % 2 else 0.20 for i in range(DAY)]
    assert n == DAY // 2


def test_no_published_reference_is_unchanged():
    # 40 published quarters: estimated index i has reference i-96 only if < 40.
    data = [0.2] * 40 + [0.5] * 96
    out, n = cap_estimated_prices(data, 40)
    # i in 40..139; reference i-96 in 0..39 for i in 96..135 only
    assert out[40:96] == [0.5] * 56
    assert out[96:] == [0.2] * 40
    assert n == 40


def test_input_not_mutated():
    data = _series([0.1] * DAY, [0.9] * DAY)
    copy = list(data)
    out, _ = cap_estimated_prices(data, DAY)
    assert data == copy
    assert out is not data


@pytest.mark.parametrize("steps", [0, -3, 192, 500])
def test_degenerate_supplier_steps_unchanged(steps):
    data = _series([0.1] * DAY, [0.9] * DAY)
    out, n = cap_estimated_prices(data, steps)
    assert out == data
    assert n == 0
    assert out is not data


def test_empty():
    assert cap_estimated_prices([], 10) == ([], 0)


def test_nan_passes_through():
    pub = [0.1] * DAY
    pub[5] = math.nan
    est = [0.9] * DAY
    est[7] = math.nan
    out, n = cap_estimated_prices(_series(pub, est), DAY)
    assert math.isnan(out[5])
    assert out[DAY + 5] == 0.9  # NaN reference: estimate untouched
    assert math.isnan(out[DAY + 7])  # NaN estimate untouched
    assert n == DAY - 2
