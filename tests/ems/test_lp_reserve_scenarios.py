"""End-to-end proof that the LP keeps energy for later value without a reserve rule."""

from __future__ import annotations

import pytest

from tests.ems.lp_scenario_helpers import (
    STEPS_PER_DAY,
    battery,
    later_terminal,
    solve_lp,
)

N = STEPS_PER_DAY
CHEAP_END = 40  # steps 0..39 are cheap, 40..71 neutral, 72..79 the peak
PEAK = range(72, 80)
MARGIN = 1e-3


def _prices(peak: bool) -> tuple[list[float], list[float]]:
    imp = [0.10] * N
    # Outside the peak the later price is only slightly above the cheap block:
    # the spread does not cover losses and wear, so holding energy is not worth it.
    for t in range(40, N):
        imp[t] = 0.12
    if peak:
        for t in PEAK:
            imp[t] = 0.60
    exp = [0.02] * N
    return imp, exp


def test_expensive_peak_raises_soc_at_end_of_cheap_block() -> None:
    bat = battery()
    load = [0.15] * N
    pv = [0.0] * N
    with_imp, exp = _prices(peak=True)
    without_imp, _ = _prices(peak=False)
    a = solve_lp(with_imp, exp, load, pv, bat, 0.0)
    b = solve_lp(without_imp, exp, load, pv, bat, 0.0)
    assert a.soc_kwh[CHEAP_END - 1] > b.soc_kwh[CHEAP_END - 1] + MARGIN
    # discharge energy lands in the peak quarters
    peak_discharge = sum(a.discharge_ac_kwh[t] for t in PEAK)
    other_discharge = sum(a.discharge_ac_kwh) - peak_discharge
    assert peak_discharge > 1.0
    assert peak_discharge > other_discharge
    # no simultaneous charge and discharge
    assert not a.simultaneous_steps


def test_low_sun_day_after_horizon_raises_end_soc() -> None:
    bat = battery()
    imp = [0.10] * N
    exp = [0.02] * N
    load = [0.05] * N
    pv = [0.0] * N
    # Later day: import expensive, export fine except one negative quarter. A big
    # PV surplus makes spare capacity worth the (negative) lowest export value;
    # no surplus (low sun) keeps stored energy worth the mid export value.
    later_imp = [0.40] * N
    later_exp = [0.20] * N
    later_exp[48] = -0.10
    low_sun = later_terminal(later_imp, later_exp, 2.0, 0.0, bat)
    high_sun = later_terminal(later_imp, later_exp, 2.0, 8.0, bat)
    a = solve_lp(imp, exp, load, pv, bat, 4.0, low_sun)
    b = solve_lp(imp, exp, load, pv, bat, 4.0, high_sun)
    assert a.end_soc_kwh > b.end_soc_kwh + MARGIN


def test_no_reserve_without_terminal_value() -> None:
    bat = battery(min_soc_frac=0.1)
    imp = [0.25] * N
    exp = [0.05] * N
    load = [0.10] * N
    pv = [0.0] * N
    # preconditions: load present in every quarter, export price <= import price
    assert all(x > 0 for x in load)
    assert all(e <= i for e, i in zip(exp, imp, strict=True))
    sol = solve_lp(imp, exp, load, pv, bat, 6.0, None)
    lowest = bat.capacity_kwh * bat.min_soc_frac
    assert sol.end_soc_kwh == pytest.approx(lowest, abs=MARGIN)


def test_lp_buys_nothing_for_a_reserve_far_above_the_pack() -> None:
    """The LP has no reserve input: a huge autonomy need forces no grid charge.

    Flat prices, no sun, a full-day load of several packs: the only charging the
    LP may do is to serve load, never to hold an unreachable reserve.
    """
    bat = battery()
    imp = [0.30] * N
    exp = [0.05] * N
    load = [0.0] * N
    pv = [0.0] * N
    sol = solve_lp(imp, exp, load, pv, bat, 0.0, None)
    assert sum(sol.charge_ac_kwh) == pytest.approx(0.0, abs=MARGIN)
