"""Bridge-level tests for the terminal value from the trailing 24 h window."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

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
    imp[191] = 0.9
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
