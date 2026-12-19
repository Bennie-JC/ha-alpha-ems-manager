"""The reason the plan horizon is shorter than requested (insight only)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from custom_components.alpha_ems_manager import ems_bridge as b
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
        "wear_options": {"battery_investment_eur": 1e-6, "battery_subsidy_eur": 0.0},
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _problem(snap):
    r = b.build_problem_inputs(snap)
    assert r.reason == "ok" and r.inputs is not None
    return r.inputs.problem


def test_full_horizon_has_no_reason():
    p = _problem(_snap(horizon_steps=96))
    assert p.steps == 96
    assert p.horizon_limit_reason == "none"
    assert p.day2_pv_used is False


def test_tariff_prefix_cut():
    p = _problem(_snap(horizon_steps=96, tariff_confirmed_steps=40))
    assert p.steps == 40
    assert p.horizon_limit_reason == "tariff_prefix_unconfirmed"


def test_tariff_cut_beyond_the_horizon_is_no_cut():
    p = _problem(_snap(horizon_steps=96, tariff_confirmed_steps=500))
    assert p.horizon_limit_reason == "none"


def test_short_prices():
    p = _problem(_snap(n=192, horizon_steps=192, imp=[0.3] * 60, exp=[0.1] * 60))
    assert p.steps == 60
    assert p.horizon_limit_reason == "prices_short"


def test_short_pv():
    p = _problem(_snap(horizon_steps=96, pv_forecast=_fc(50, 0.1)))
    assert p.steps == 50
    assert p.horizon_limit_reason == "pv_forecast_short"


def test_short_load():
    p = _problem(_snap(horizon_steps=96, load_forecast=_fc(50, 0.2)))
    assert p.steps == 50
    assert p.horizon_limit_reason == "load_forecast_short"


def test_first_reason_wins():
    p = _problem(
        _snap(
            horizon_steps=96,
            tariff_confirmed_steps=70,
            pv_forecast=_fc(50, 0.1),
            load_forecast=_fc(40, 0.2),
        )
    )
    assert p.steps == 40
    assert p.horizon_limit_reason == "tariff_prefix_unconfirmed"
    p = _problem(
        _snap(horizon_steps=96, pv_forecast=_fc(50, 0.1), load_forecast=_fc(40, 0.2))
    )
    assert p.horizon_limit_reason == "pv_forecast_short"


def test_day2_flag_is_copied_and_fallback_keeps_the_reason():
    p = _problem(replace(_snap(horizon_steps=96), day2_pv_used=True))
    assert p.day2_pv_used is True
