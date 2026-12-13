"""Terminal value of stored energy over SoC in the base LP."""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    build_and_solve,
    terminal_from_outlook,
    terminal_from_scenarios,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
    conservative_import_price,
)

BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.05,
)
N = 8


def _solve(terminal, soc0=5.0, imp=0.3, exp=0.1, pv=0.0, load=0.0, battery=BAT):
    n = N
    p = Problem(
        steps=n,
        step_h=0.25,
        import_price=[imp] * n,
        export_price=[exp] * n,
        load_kwh=[load] * n,
        pv_kwh=[pv] * n,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=soc0,
        terminal=terminal,
    )
    return build_and_solve(p)


def test_scenario_slopes_match_the_spec_example() -> None:
    t = terminal_from_scenarios([0.30] * 96, [0.10] * 96, 4.75, 0.0, BAT)
    assert t.usable_kwh == pytest.approx(10.0)
    assert t.breakpoints_kwh == pytest.approx((5.0,), abs=1e-9)
    assert t.slopes_eur_kwh == pytest.approx((0.235, 0.045), abs=1e-9)


def test_surplus_adds_a_low_segment_and_merges_equal_slopes() -> None:
    t = terminal_from_scenarios([0.3] * 4, [-0.2, 0.1, 0.1, 0.1], 4.75, 2.0, BAT)
    assert len(t.slopes_eur_kwh) == 3
    assert t.breakpoints_kwh[1] == pytest.approx(10.0 - 2.0 * 0.95)
    flat = terminal_from_scenarios([0.1] * 4, [0.1] * 4, 4.75, 2.0, BAT)
    assert flat.breakpoints_kwh == () and len(flat.slopes_eur_kwh) == 1


@pytest.mark.parametrize(
    ("bps", "slopes"),
    [
        ((5.0,), (0.2,)),
        ((), (0.2, 0.1)),
        ((6.0, 5.0), (0.3, 0.2, 0.1)),
        ((5.0, 5.0), (0.3, 0.2, 0.1)),
        ((0.0,), (0.2, 0.1)),
        ((10.0,), (0.2, 0.1)),
        ((11.0,), (0.2, 0.1)),
        ((5.0,), (0.1, 0.2)),
    ],
)
def test_invalid_terminal_values_raise(bps, slopes) -> None:
    with pytest.raises(ValueError, match=r"slopes|breakpoints|usable"):
        TerminalValue(10.0, bps, slopes)


def test_value_is_continuous_and_concave() -> None:
    t = TerminalValue(10.0, (5.0,), (0.2, 0.05))
    assert t.value(0.0) == 0.0
    assert t.value(5.0) == pytest.approx(1.0)
    assert t.value(10.0) == pytest.approx(1.25)
    assert t.value(2.5) == pytest.approx(0.5)


def test_higher_later_import_price_gives_higher_end_soc() -> None:
    ends = []
    for later in (0.05, 0.15, 0.25, 0.35, 0.50):
        t = terminal_from_scenarios([later] * 96, [0.0] * 96, 20.0, 0.0, BAT)
        ends.append(_solve(t, imp=0.2, exp=0.0).end_soc_kwh)
    assert all(b >= a - 1e-9 for a, b in pairwise(ends))
    assert ends[-1] > ends[0] + 1.0


def test_surplus_with_negative_export_keeps_room() -> None:
    later_export = [0.3] * 90 + [-0.3] * 6  # mean positive, worst quarter negative
    plain = terminal_from_scenarios([0.3] * 96, later_export, 2.0, 0.0, BAT)
    surplus = terminal_from_scenarios([0.3] * 96, later_export, 2.0, 8.0, BAT)
    # Free grid energy tempts the plan to fill up; room for the surplus must win.
    full = _solve(plain, soc0=5.0, imp=0.0, exp=0.0).end_soc_kwh
    roomy = _solve(surplus, soc0=5.0, imp=0.0, exp=0.0).end_soc_kwh
    assert full == pytest.approx(10.0, abs=1e-6)
    assert roomy < full - 1.0


def test_zero_constant_value_empties_the_battery() -> None:
    s = _solve(TerminalValue.constant(10.0, 0.0), soc0=8.0, exp=0.2, imp=0.4)
    assert s.end_soc_kwh == pytest.approx(0.0, abs=1e-6)


def test_end_soc_present_without_and_with_terminal() -> None:
    for t in (None, TerminalValue.constant(10.0, 0.1)):
        s = _solve(t)
        assert np.isfinite(s.end_soc_kwh) and s.end_soc_kwh == s.soc_kwh[-1]
    assert "terminal" in _solve(TerminalValue.constant(10.0, 0.1)).term_values


def test_terminal_must_match_the_battery() -> None:
    with pytest.raises(ValueError, match="usable_kwh"):
        _solve(TerminalValue.constant(7.0, 0.1))


def test_fill_before_a_price_rise_after_the_horizon_ends_full() -> None:
    # Horizon prices are flat and cheap; the period after it is much dearer and
    # the expected load there exceeds the pack, so every kWh stored is worth
    # more than it costs now.
    rise = terminal_from_scenarios([0.60] * 96, [0.05] * 96, 20.0, 0.0, BAT)
    flat = terminal_from_scenarios([0.20] * 96, [0.05] * 96, 20.0, 0.0, BAT)
    after_rise = _solve(rise, soc0=2.0, imp=0.20, exp=0.05)
    no_rise = _solve(flat, soc0=2.0, imp=0.20, exp=0.05)
    assert after_rise.end_soc_kwh == pytest.approx(10.0, abs=1e-6)
    assert no_rise.end_soc_kwh < after_rise.end_soc_kwh - 1.0


_PEAK = [0.2] * 18 + [0.9, 0.9]  # n = 20, 10 % expensive


def test_outlook_peak_raises_first_slope():
    out = terminal_from_outlook(_PEAK, [0.1] * 20, 2.0, 1.0, BAT)
    base = terminal_from_scenarios(_PEAK, [0.1] * 20, 2.0, 1.0, BAT)
    assert out.slopes_eur_kwh[0] > base.slopes_eur_kwh[0]
    assert all(b <= a for a, b in pairwise(out.slopes_eur_kwh))


def test_outlook_uniform_prices_match_scenarios():
    args = ([0.3] * 10, [0.1] * 10, 2.0, 1.0, BAT)
    assert terminal_from_outlook(*args) == terminal_from_scenarios(*args)


def test_outlook_short_list_and_q1_use_max_price():
    prices = [0.1, 0.5, 0.2, 0.3]  # n=4 < 1/(1-0.8)=5
    exp = [0.05] * 4
    eta_d = BAT.nominal_efficiencies()[1]
    want = 0.5 * eta_d - BAT.wear_eur_per_dc_kwh
    short = terminal_from_outlook(prices, exp, 2.0, 1.0, BAT)
    full = terminal_from_outlook(prices, exp, 2.0, 1.0, BAT, peak_quantile=1.0)
    assert short.slopes_eur_kwh[0] == pytest.approx(want)
    assert full.slopes_eur_kwh[0] == pytest.approx(want)


def test_outlook_nearest_rank_top_set():
    prices = [0.1] * 8 + [0.4, 0.6]  # n=10, q=0.8 -> k=2
    tv = terminal_from_outlook(prices, [0.05] * 10, 2.0, 1.0, BAT)
    eta_d = BAT.nominal_efficiencies()[1]
    assert tv.slopes_eur_kwh[0] == pytest.approx(0.5 * eta_d - 0.05)


def test_outlook_lower_surplus_not_lower_slope_at_high_soc():
    lo = terminal_from_outlook(_PEAK, [0.1] * 20, 2.0, 0.5, BAT)
    hi = terminal_from_outlook(_PEAK, [0.1] * 20, 2.0, 6.0, BAT)
    x = 9.0
    assert lo.value(x) - lo.value(x - 0.1) >= hi.value(x) - hi.value(x - 0.1) - 1e-9


@pytest.mark.parametrize("q", [0.0, -0.1, 1.1, float("nan"), float("inf")])
def test_outlook_rejects_bad_quantile(q):
    with pytest.raises(ValueError, match="peak_quantile"):
        terminal_from_outlook([0.3], [0.1], 1.0, 1.0, BAT, peak_quantile=q)


@pytest.mark.parametrize(
    ("imp", "exp", "load", "sur"),
    [
        ([], [0.1], 1.0, 1.0),
        ([0.3], [], 1.0, 1.0),
        ([0.3], [0.1], -1.0, 1.0),
        ([0.3], [0.1], 1.0, -1.0),
    ],
)
def test_outlook_rejects_bad_input(imp, exp, load, sur):
    with pytest.raises(ValueError, match=r"empty|>= 0"):
        terminal_from_outlook(imp, exp, load, sur, BAT)


# --- conservative (capped) first slope ----------------------------------------


def test_conservative_price_is_min_of_q25_and_trailing_mean():
    later = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]  # q25 nearest rank = 0.2
    assert conservative_import_price(later, [0.5] * 4) == pytest.approx(0.2)
    assert conservative_import_price(later, [0.1, 0.1]) == pytest.approx(0.1)


def test_conservative_price_short_trailing_window_and_single_element():
    # Fewer than 96 quarters and a one-element list are both valid.
    assert conservative_import_price([0.4], [0.3]) == pytest.approx(0.3)
    assert conservative_import_price([0.2], [0.3]) == pytest.approx(0.2)
    assert conservative_import_price([0.2, 0.9], [0.5] * 10) == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("later", "trailing", "q"),
    [
        ([], [0.3], 0.25),
        ([0.3], [], 0.25),
        ([float("nan")], [0.3], 0.25),
        ([0.3], [float("inf")], 0.25),
        ([0.3], [0.3], 0.0),
        ([0.3], [0.3], 1.5),
    ],
)
def test_conservative_price_rejects_bad_input(later, trailing, q):
    with pytest.raises(ValueError, match=r"empty|finite"):
        conservative_import_price(later, trailing, q)


def test_cap_lowers_only_the_first_slope_and_keeps_concavity():
    exp = [0.1] * 20
    free = terminal_from_outlook(_PEAK, exp, 2.0, 1.0, BAT)
    capped = terminal_from_outlook(
        _PEAK, exp, 2.0, 1.0, BAT, max_high_import_eur_kwh=0.3
    )
    eta_d = BAT.nominal_efficiencies()[1]
    assert capped.slopes_eur_kwh[0] == pytest.approx(
        0.3 * eta_d - BAT.wear_eur_per_dc_kwh
    )
    assert capped.slopes_eur_kwh[0] < free.slopes_eur_kwh[0]
    assert all(b <= a for a, b in pairwise(capped.slopes_eur_kwh))
    assert capped.slopes_eur_kwh[1:] == free.slopes_eur_kwh[1:]


def test_cap_above_the_price_changes_nothing_and_default_is_unchanged():
    exp = [0.1] * 20
    free = terminal_from_scenarios(_PEAK, exp, 2.0, 1.0, BAT)
    assert free == terminal_from_scenarios(
        _PEAK, exp, 2.0, 1.0, BAT, max_high_import_eur_kwh=5.0
    )
    capped = terminal_from_scenarios(
        _PEAK, exp, 2.0, 1.0, BAT, max_high_import_eur_kwh=0.15
    )
    assert capped.slopes_eur_kwh[0] <= free.slopes_eur_kwh[0]


def test_cap_below_the_export_slope_pulls_the_mid_slope_down():
    # The min chain keeps concavity when the cap undercuts the export value.
    t = terminal_from_scenarios(
        [0.3] * 10, [0.2] * 10, 2.0, 0.0, BAT, max_high_import_eur_kwh=0.1
    )
    assert all(b <= a for a, b in pairwise(t.slopes_eur_kwh))
