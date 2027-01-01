"""Bridge-level tests for the terminal value from the trailing 24 h window."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.insight.snapshot import terminal_detail

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(n: int = 192, imp=None, exp=None, **kw) -> b.BridgeSnapshot:
    base = {
        "now": T0,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 81.0,
        "prices_start": T0,
        "import_prices": tuple(imp if imp is not None else [0.30] * n),
        "export_prices": tuple(exp if exp is not None else [0.10] * n),
        "market_prices": tuple([0.1] * n),
        "load_forecast": _fc(n, 0.2),
        "pv_forecast": _fc(n, 0.1),
        # Wear is not under test here. A stored 0.0 is inert now (a stored value is
        # only a floor), so a negligible investment keeps the derived wear near 0.
        "wear_options": {"battery_investment_eur": 1e-6, "battery_subsidy_eur": 0.0},
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _problem(snap):
    r = b.build_problem_inputs(snap)
    assert r.reason == "ok" and r.inputs is not None
    return r.inputs.problem


def test_slopes_flat_prices():
    # 1.92 kWh load, no surplus: a high slope first, then the export slopes.
    t = _problem(
        _snap(n=96, load_forecast=_fc(96, 0.02), pv_forecast=_fc(96, 0.0))
    ).terminal
    assert t is not None
    assert t.slopes_eur_kwh[0] == pytest.approx(0.27, abs=1e-9)
    assert t.slopes_eur_kwh[-1] == pytest.approx(0.09, abs=1e-9)


def test_trailing_window_only():
    base = _problem(_snap()).terminal
    imp = [0.30] * 192
    imp[0] = 0.9
    assert _problem(_snap(imp=imp)).terminal == base
    imp = [0.30] * 192
    imp[96:] = [0.40] * 96
    assert _problem(_snap(imp=imp)).terminal != base


def test_usable_matches_battery_with_min_soc():
    p = _problem(_snap(battery_min_soc_percent=20.0))
    assert p.terminal.usable_kwh == pytest.approx(p.battery.usable_kwh, abs=1e-9)


def test_disabled_gives_none():
    assert _problem(_snap(terminal_enabled=False)).terminal is None


def test_digest_unchanged_by_terminal():
    a = b.build_problem_inputs(_snap()).inputs
    c = b.build_problem_inputs(_snap(terminal_enabled=False)).inputs
    assert a.price_set_id == c.price_set_id


def _battery(wear: float = 0.0) -> BatterySpec:
    eta = 0.9
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=1.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        bands=(EfficiencyBand(5.0, eta, eta),),
        wear_eur_per_dc_kwh=wear,
    )


def test_wear_lowers_top_slope():
    n = 96
    t = b.terminal_for_horizon(
        [0.3] * n, [0.1] * n, [0.2] * n, [0.1] * n, _battery(0.02), 0.25
    )
    assert t.slopes_eur_kwh[0] == pytest.approx(0.25, abs=1e-9)


def test_short_or_empty_series_give_none():
    bat = _battery()
    assert (
        b.terminal_for_horizon(
            [0.3] * 95, [0.1] * 96, [0.2] * 96, [0.1] * 96, bat, 0.25
        )
        is None
    )
    assert b.terminal_for_horizon([], [], [], [], bat, 0.25) is None
    assert (
        b.terminal_for_horizon(
            [0.3] * 96, [0.1] * 96, [0.2] * 96, [0.1] * 95, bat, 0.25
        )
        is None
    )


def test_non_finite_price_window_does_not_raise():
    # NaN prices are rejected earlier; the bridge never raises either way.
    r = b.build_problem_inputs(replace(_snap(), import_prices=(float("nan"),) * 192))
    assert r.inputs is None


# --- scenario terminal on the extended horizon ---------------------------------


def _band(vals, spread: float = 0.0) -> ForecastSeries:
    v = tuple(vals)
    lo = tuple(max(0.0, x * (1 - spread)) for x in v)
    hi = tuple(x * (1 + spread) for x in v)
    return ForecastSeries(T0, T0, 15, lo, v, hi)


def _scn(
    steps: int = 288,
    sun=(),
    step_h: float = 0.25,
    battery=None,
    imp=0.30,
    exp=0.10,
    spread: float = 0.3,
    load_kw: float = 0.02,
    exports=None,
):
    """Terminal from a flat load with PV ``sun`` quarters (indices) at 1 kW."""
    load = _band([load_kw] * steps, spread)
    pv = _band([0.6 if i in set(sun) else 0.0 for i in range(steps)], spread)
    return b.terminal_from_scenario_tail(
        [imp] * steps,
        exports if exports is not None else [exp] * steps,
        load,
        pv,
        battery or _battery(),
        step_h,
        steps,
    )


def test_sun_at_the_end_lowers_the_top_value():
    # Export prices vary over the tail, so s_mid (mean) differs from s_low (min).
    exports = [0.10, 0.06] * 144
    dark = _scn(exports=exports)
    sunny = _scn(sun=range(288 - 60, 288 - 52), exports=exports)
    assert dark is not None and sunny is not None
    u = dark.usable_kwh
    assert sunny.value(u) < dark.value(u)
    # b2 sits below the full battery with sun, and at u (no breakpoint) without.
    b2 = sunny.breakpoints_kwh[-1]
    assert b2 < u
    assert dark.breakpoints_kwh[-1] < u and len(dark.slopes_eur_kwh) == 2
    # The slope above b2 is s_low, the lowest one.
    assert sunny.slopes_eur_kwh[-1] == pytest.approx(0.06 * 0.9)
    assert sunny.slopes_eur_kwh[-1] == min(sunny.slopes_eur_kwh)
    assert sunny.value(u) - sunny.value(b2) == pytest.approx(
        (u - b2) * sunny.slopes_eur_kwh[-1]
    )


def test_three_sunny_days_then_dark_stays_concave():
    steps = 384
    sun = [i for i in range(steps - 96) if (i % 96) in range(36, 60)]
    t = _scn(steps=steps, sun=sun)
    assert t is not None
    assert t.value(0.0) <= t.value(t.usable_kwh / 2) <= t.value(t.usable_kwh)
    s = t.slopes_eur_kwh
    assert all(a >= c for a, c in pairwise(s))
    assert all(x >= 0 for x in s)


def test_wear_lowers_the_top_slope_on_the_scenario_path():
    sun = range(200, 250)
    base = _scn(sun=sun)
    worn = _scn(sun=sun, battery=_battery(0.02))
    assert worn.slopes_eur_kwh[-1] == pytest.approx(base.slopes_eur_kwh[-1] - 0.02)
    assert worn.slopes_eur_kwh[0] == pytest.approx(base.slopes_eur_kwh[0] - 0.02)


def test_scenario_terminal_is_deterministic():
    sun = range(200, 250)
    assert _scn(sun=sun) == _scn(sun=sun)


def test_scenario_terminal_failures_give_none():
    bat = _battery()
    ok = _band([0.1] * 288, 0.2)
    imp, exp = [0.3] * 288, [0.1] * 288
    call = b.terminal_from_scenario_tail
    assert call(imp, exp, ok, ok, bat, 0.25, 288) is not None
    # Missing or short series.
    assert call(imp, exp, None, ok, bat, 0.25, 288) is None
    assert call(imp, exp, ok, None, bat, 0.25, 288) is None
    short = _band([0.1] * 95)
    assert call(imp[:95], exp[:95], short, short, bat, 0.25, 95) is None
    assert call([], [], _band([]), _band([]), bat, 0.25, 0) is None
    assert call(imp[:-1], exp, ok, ok, bat, 0.25, 288) is None
    assert call(imp, exp, _band([0.1] * 287), ok, bat, 0.25, 288) is None
    # NaN price.
    assert call([float("nan")] * 288, exp, ok, ok, bat, 0.25, 288) is None
    # A bad band (p10 > p50) cannot be built as a series; one built around the
    # constructor is still rejected by the scenario input checks.
    bad = object.__new__(ForecastSeries)
    for k, v in (
        ("issued_at", T0),
        ("start", T0),
        ("step_minutes", 15),
        ("p10", (0.5,) * 288),
        ("p50", (0.1,) * 288),
        ("p90", (0.2,) * 288),
    ):
        object.__setattr__(bad, k, v)
    assert call(imp, exp, bad, ok, bat, 0.25, 288) is None
    # Non-uniform step.
    odd = object.__new__(ForecastSeries)
    for k in ("issued_at", "start", "p10", "p50", "p90"):
        object.__setattr__(odd, k, getattr(ok, k))
    object.__setattr__(odd, "step_minutes", 30)
    assert call(imp, exp, ok, odd, bat, 0.25, 288) is None
    # No usable step length.
    assert call(imp, exp, ok, ok, bat, 0.0, 288) is None


def test_tail_is_24_hours_for_any_step():
    # Sun only in the quarters before the last 48: a 30-minute step (tail 48)
    # ignores it, a 15-minute step (tail 96) sees it.
    steps = 288
    sun = range(steps - 96, steps - 48)
    dark = _scn(step_h=0.5)
    assert _scn(step_h=0.5, sun=sun) == dark
    assert _scn(step_h=0.25, sun=sun) != _scn(step_h=0.25)
    # Tail longer than the horizon: no terminal.
    assert _scn(steps=40, step_h=0.5) is None


def test_extended_horizon_build_uses_scenario_terminal():
    n = 288
    sun = [0.6 if i >= n - 60 else 0.0 for i in range(n)]
    kw = {"horizon_steps": n, "load_forecast": _band([0.02] * n, 0.3)}
    sunny_p = _problem(_snap(n=n, pv_forecast=_band(sun, 0.3), **kw))
    assert sunny_p.terminal_basis == "scenario_tail"
    sunny = sunny_p.terminal
    dark = _problem(_snap(n=n, pv_forecast=_band([0.0] * n, 0.3), **kw)).terminal
    assert sunny is not None and dark is not None
    assert sunny.value(sunny.usable_kwh) < dark.value(dark.usable_kwh)
    # Disabled stays disabled on the extended horizon.
    off = _problem(
        _snap(n=n, pv_forecast=_band(sun, 0.3), terminal_enabled=False, **kw)
    )
    assert off.terminal is None


@pytest.mark.parametrize("n", [8, 48, 95])
def test_horizons_below_96_steps_carry_a_filled_terminal(n):
    p = _problem(_snap(n, terminal_enabled=True))
    assert p.steps == n
    assert p.terminal is not None
    assert p.terminal_basis == "horizon_tail_filled"


@pytest.mark.parametrize("n", [8, 48, 95])
def test_filled_terminal_switches_and_unusable_series(n):
    off = _problem(_snap(n, terminal_enabled=False))
    assert off.terminal is None and off.terminal_basis == "none"
    unc = _problem(_snap(n, tariffs_confirmed=False))
    assert unc.terminal is None and unc.terminal_basis == "none_unconfirmed_tariffs"


def test_filled_terminal_needs_equal_length_series_of_min_steps():
    args = ([0.3] * 20, [0.1] * 20, [0.2] * 20, [0.1] * 20)
    assert b.terminal_for_horizon(*args, _battery(), 0.25) is not None
    for k in range(4):
        odd = [list(s) for s in args]
        odd[k] = odd[k][:19]
        assert b.terminal_for_horizon(*odd, _battery(), 0.25) is None
    empty = ([],) * 4
    assert b.terminal_for_horizon(*empty, _battery(), 0.25) is None
    short = ([0.3] * 7, [0.1] * 7, [0.2] * 7, [0.1] * 7)
    assert b.terminal_for_horizon(*short, _battery(), 0.25) is None


@pytest.mark.parametrize("n", [96, 192])
def test_full_horizons_keep_the_horizon_tail_terminal(n):
    imp = _day_night(n)
    p = _problem(_snap(n=n, imp=imp))
    assert p.terminal_basis == "horizon_tail"
    ref = b.terminal_for_horizon(
        list(p.import_price)[-96:],
        list(p.export_price)[-96:],
        list(p.load_kwh)[-96:],
        list(p.pv_kwh)[-96:],
        p.battery,
        0.25,
    )
    assert ref is not None and p.terminal is not None
    assert p.terminal.slopes_eur_kwh == pytest.approx(ref.slopes_eur_kwh)


def test_first_filled_slope_is_capped_by_the_conservative_price():
    n = 20
    imp = _day_night(n)
    cycled = [imp[i % n] for i in range(96)]
    t = _problem(_snap(n=n, imp=imp)).terminal
    assert t is not None
    assert t.slopes_eur_kwh[0] <= b.conservative_import_price(cycled, cycled) + 1e-9


def test_filled_terminal_keeps_the_battery_above_the_reserve():
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    n = 95
    prices = _day_night(n)
    snap = _snap(
        n=n,
        soc_kwh=9.0,
        imp=prices,
        exp=[0.05] * n,
        load_forecast=_fc(n, 0.05),
        pv_forecast=_fc(n, 0.0),
    )
    p = _problem(snap)
    assert p.terminal is not None
    with_t = build_and_solve(p)
    bare = build_and_solve(replace(p, terminal=None))
    reserve = p.battery.capacity_kwh * p.battery.min_soc_frac
    assert bare.end_soc_kwh == pytest.approx(reserve, abs=1e-3)
    assert with_t.end_soc_kwh > reserve + 1.0


def _day_night(n: int) -> list[float]:
    # Invented daily price pattern: cheap night, dear evening, repeats per day.
    day = [0.10] * 24 + [0.25] * 40 + [0.45] * 16 + [0.25] * 16
    return [day[i % 96] for i in range(n)]


def _solve_bridge(n: int, soc: float):
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    prices = _day_night(n)
    snap = _snap(
        n=n,
        soc_kwh=soc,
        imp=prices,
        exp=[0.05] * n,
        load_forecast=_fc(n, 0.15),
        pv_forecast=_fc(n, 0.05),
    )
    p = _problem(snap)
    assert p.terminal is not None
    return build_and_solve(p)


def test_first_day_decisions_barely_change_with_a_longer_horizon():
    short = _solve_bridge(96, 5.0)
    long = _solve_bridge(192, 5.0)
    # Stated tolerance: 15 % of the 10 kWh pack on any first-day energy total.
    tol_kwh = 1.5
    for field in ("charge_ac_kwh", "discharge_ac_kwh", "import_kwh"):
        a = float(getattr(short, field)[:96].sum())
        c = float(getattr(long, field)[:96].sum())
        assert abs(a - c) < tol_kwh, (field, a, c)
    # Report the end SoC of both runs and where the first day ends in the long one.
    assert abs(short.end_soc_kwh - float(long.soc_kwh[95])) < tol_kwh
    assert long.end_soc_kwh == pytest.approx(short.end_soc_kwh, abs=tol_kwh)


def _outlook(**kw) -> b.LaterOutlook:
    base = {
        "import_prices": (0.30,) * 40 + (0.60,) * 8,
        "export_prices": (0.10,) * 48,
        "expected_load_kwh": 3.0,
        "expected_surplus_kwh": 0.0,
    }
    base.update(kw)
    return b.LaterOutlook(**base)


def _low_outlook(**kw) -> b.LaterOutlook:
    # Cheap later prices with a rare expensive evening peak.
    return _outlook(import_prices=(0.20,) * 36 + (0.60,) * 12, **kw)


def test_outlook_first_slope_is_capped_between_export_and_uncapped():
    snap = _snap(n=96, later_outlook=_low_outlook())
    p = _problem(snap)
    t = p.terminal
    assert t is not None
    eta_d = p.battery.nominal_efficiencies()[1]
    w = p.battery.wear_eur_per_dc_kwh
    # cap = min(q25 later = 0.20, trailing mean = 0.30) = 0.20
    assert t.slopes_eur_kwh[0] == pytest.approx(0.20 * eta_d - w, abs=1e-9)
    assert t.slopes_eur_kwh[0] > p.export_price[-1] * eta_d - w
    uncapped = b.terminal_from_outlook(
        (0.20,) * 36 + (0.60,) * 12,
        (0.10,) * 48,
        3.0,
        0.0,
        p.battery,
    )
    assert t.slopes_eur_kwh[0] < uncapped.slopes_eur_kwh[0]


def test_outlook_cap_never_exceeds_trailing_mean():
    # q25 of the later prices (0.50) is above the trailing mean (0.30).
    snap = _snap(n=96, later_outlook=_outlook(import_prices=(0.50,) * 48))
    p = _problem(snap)
    eta_d = p.battery.nominal_efficiencies()[1]
    assert p.terminal.slopes_eur_kwh[0] == pytest.approx(
        0.30 * eta_d - p.battery.wear_eur_per_dc_kwh, abs=1e-9
    )


def test_outlook_plan_keeps_energy_instead_of_exporting_at_a_low_last_hour():
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    n = 96
    imp = [0.30] * n
    exp = [0.10] * (n - 4) + [0.02] * 4  # low last-hour export price
    snap = _snap(
        n=n,
        imp=imp,
        exp=exp,
        soc_kwh=8.0,
        load_forecast=_fc(n, 0.0),
        pv_forecast=_fc(n, 0.0),
        later_outlook=_low_outlook(),
    )
    sol = build_and_solve(_problem(snap))
    bare = build_and_solve(
        _problem(replace(snap, later_outlook=None, terminal_enabled=False))
    )
    # Without a terminal value the battery is emptied at the export price; with
    # it the energy the evening peak needs (3 kWh load) stays in the battery.
    assert sol.end_soc_kwh > bare.end_soc_kwh + 2.0
    assert sol.end_soc_kwh >= 3.0


def test_unconfirmed_tariffs_build_no_terminal_even_with_an_outlook():
    snap = _snap(n=96, tariffs_confirmed=False, later_outlook=_low_outlook())
    p = _problem(snap)
    assert p.terminal is None
    assert p.block_arbitrage is True
    assert p.terminal_basis == "none_unconfirmed_tariffs"


def test_unconfirmed_tariffs_build_no_terminal_on_every_path():
    for kw in ({"n": 96}, {"n": 192}, {"n": 96, "terminal_enabled": False}):
        p = _problem(_snap(tariffs_confirmed=False, **kw))
        assert p.terminal is None
        assert p.terminal_basis == "none_unconfirmed_tariffs"


def test_basis_per_path():
    assert _problem(_snap(n=96, later_outlook=_outlook())).terminal_basis == (
        "conservative_outlook"
    )
    assert _problem(_snap(n=96)).terminal_basis == "horizon_tail"
    assert _problem(_snap(n=96, terminal_enabled=False)).terminal_basis == "none"
    # A horizon under 24 h gets a terminal value from a cycled stand-in day.
    short = _problem(_snap(n=16))
    assert short.terminal is not None
    assert short.terminal_basis == "horizon_tail_filled"
    # The outlook path keeps its own basis on a short horizon.
    out = _problem(_snap(n=16, later_outlook=_outlook()))
    assert out.terminal_basis == "conservative_outlook"
    bad = _problem(_snap(n=96, later_outlook=_outlook(import_prices=())))
    assert bad.terminal is None and bad.terminal_basis == "none"


def test_slope_equals_first_terminal_slope():
    p = _problem(_snap(n=96))
    assert p.terminal is not None
    assert p.terminal.slopes_eur_kwh[0] == pytest.approx(0.27, abs=1e-9)


def test_no_outlook_leaves_problem_unchanged():
    assert _problem(_snap(n=96)) == _problem(_snap(n=96, later_outlook=None))


def test_terminal_disabled_ignores_outlook():
    snap = _snap(n=96, terminal_enabled=False, later_outlook=_outlook())
    assert _problem(snap).terminal is None


def test_outlook_selects_outlook_terminal_on_extended_horizon():
    p = _problem(_snap(later_outlook=_low_outlook()))
    assert p.terminal is not None
    assert p.terminal_basis == "conservative_outlook"


def test_invalid_outlook_gives_no_terminal():
    snap = _snap(n=96, later_outlook=_outlook(import_prices=()))
    assert _problem(snap).terminal is None


def test_net_load_lowers_the_first_breakpoint_below_usable():
    # Total load (19.2 kWh) exceeds the usable capacity: the top slope covers
    # it all. The net load (3 kWh) is below it: the top slope ends earlier.
    battery = _problem(_snap(n=96)).battery
    usable = battery.usable_kwh

    def term(load_kwh):
        return b.terminal_from_outlook(
            (0.20,) * 36 + (0.60,) * 12, (0.10,) * 48, load_kwh, 0.0, battery
        )

    total, net = term(19.2), term(3.0)
    assert 19.2 > usable > 3.0
    assert net.breakpoints_kwh != total.breakpoints_kwh
    assert net.breakpoints_kwh[0] == pytest.approx(
        3.0 / battery.nominal_efficiencies()[1]
    )


def _flat_outlook(imp: float | list[float], load: float = 1.0) -> b.LaterOutlook:
    prices = tuple(imp) if isinstance(imp, list) else (imp,) * 96
    return b.LaterOutlook(prices, (0.05,) * len(prices), load, 0.0)


def _detail(snap):
    p = _problem(snap)
    return p, terminal_detail(
        p.terminal, 1.0, 0.0, p.terminal_basis, p.terminal_outlook
    )


@pytest.mark.parametrize(
    ("outlook_price", "binding", "clamp"),
    [(0.20, "p25", 0.20), (0.50, "mean", 0.30), (0.30, "tie", 0.30)],
)
def test_outlook_price_and_clamp_binding(outlook_price, binding, clamp):
    """AC-1/AC-2/AC-3: trailing mean is 0.30; the lower bound is named."""
    p, det = _detail(_snap(later_outlook=_flat_outlook(outlook_price)))
    d = dict(det)
    assert p.terminal_basis == "conservative_outlook"
    assert d["outlook_price_eur_kwh"] == pytest.approx(outlook_price)
    assert d["outlook_p25_eur_kwh"] == pytest.approx(outlook_price)
    assert d["trailing_mean_eur_kwh"] == pytest.approx(0.30)
    assert d["clamp_eur_kwh"] == pytest.approx(clamp)
    assert d["clamp_binding"] == binding
    # The top slope is built from the clamp: slope = clamp x eta_d - wear.
    eta_d = p.battery.nominal_efficiencies()[1]
    wear = p.battery.wear_eur_per_dc_kwh
    assert p.terminal.slopes_eur_kwh[0] == pytest.approx(clamp * eta_d - wear)


def test_outlook_detail_is_null_on_other_paths():
    for kw in ({}, {"terminal_enabled": False}, {"tariffs_confirmed": False}):
        p, det = _detail(_snap(**kw))
        assert p.terminal_outlook is None
        if det is not None:
            d = dict(det)
            for key in (
                "outlook_price_eur_kwh",
                "outlook_p25_eur_kwh",
                "trailing_mean_eur_kwh",
                "clamp_eur_kwh",
                "clamp_binding",
            ):
                assert d[key] is None


def test_digest_unchanged_by_terminal_outlook_detail():
    a = b.build_problem_inputs(_snap(later_outlook=_flat_outlook(0.20))).inputs
    c = b.build_problem_inputs(_snap()).inputs
    assert a.price_set_id == c.price_set_id
