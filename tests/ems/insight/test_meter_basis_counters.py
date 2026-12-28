"""Daily meter basis from cumulative counters."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.meter_basis import (
    counter_meter_basis_diff,
)

OK = ((100.0, 110.0), (50.0, 52.0), (200.0, 209.0), (80.0, 81.0))


def test_valid_pairs_keep_sign():
    kwh, reason = counter_meter_basis_diff(*OK)
    assert reason is None
    assert kwh == pytest.approx((10 - 2) - (9 - 1))
    kwh, _ = counter_meter_basis_diff((0.0, 1.0), (0.0, 5.0), (0.0, 1.0), (0.0, 2.0))
    assert kwh == pytest.approx(-3.0)
    kwh, _ = counter_meter_basis_diff((0.0, 10.0), (0.0, 0.0), (0.0, 8.0), (0.0, 0.0))
    assert kwh == pytest.approx(2.0)


@pytest.mark.parametrize("idx", range(4))
@pytest.mark.parametrize(
    "bad",
    [
        None,
        (1.0, float("nan")),
        (float("inf"), 2.0),
        (True, 2.0),
        (1.0, False),
        (1.0,),
        "ab",
    ],
)
def test_missing_or_invalid_is_no_counter(idx, bad):
    args = list(OK)
    args[idx] = bad
    assert counter_meter_basis_diff(*args) == (None, "no_counter")


@pytest.mark.parametrize("idx", range(4))
def test_decreasing_counter_is_reset(idx):
    args = list(OK)
    args[idx] = (100.0, 99.9)
    assert counter_meter_basis_diff(*args) == (None, "counter_reset")


def test_all_zero_delta_is_real_zero():
    kwh, reason = counter_meter_basis_diff(*[(5.0, 5.0)] * 4)
    assert kwh == 0.0 and reason is None
    assert kwh is not None
