"""Tests for the heating component fit."""

from __future__ import annotations

import math
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.load_components import (
    BOILER_MODELLED,
    BOILER_NO_ROLE,
    BOILER_OK,
    HEATING_NO_SLOPE,
    HEATING_OK,
    HEATING_TOO_FEW_DAYS,
    boiler_profile,
    fit_heating,
    heating_energy_kwh,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
    DailyRow,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_roles import BaseDay
from tests.ems.forecast.synth_load import make_series


def _day(i: int, temp: float, kwh: float | None) -> BaseDay:
    row = DailyRow(
        date(2026, 1, 1) + timedelta(days=i),
        kwh or 0.0,
        temp,
        max(15.0 - temp, 0.0),
        0.0,
    )
    return BaseDay(row, kwh)


def _linear(n: int, slope: float) -> list[BaseDay]:
    return [
        _day(i, t, 8.0 + slope * max(0.0, 16.0 - t))
        for i, t in ((i, -2.0 + i * 0.7) for i in range(n))
    ]


def test_heating_energy_zero_at_and_above_balance() -> None:
    assert heating_energy_kwh(0.9, 16.0) == 0.0
    assert heating_energy_kwh(0.9, 25.0) == 0.0
    assert math.isclose(heating_energy_kwh(0.9, 6.0), 9.0)


def test_exact_slope_recovered() -> None:
    out = fit_heating(_linear(30, 0.9))
    assert out["status"] == HEATING_OK
    assert math.isclose(out["slope_kwh_per_k"], 0.9, rel_tol=1e-9)
    assert out["t_heat"] == 16.0 and out["days"] == 30


def test_slope_never_negative() -> None:
    out = fit_heating(_linear(30, -0.5))
    assert out["status"] == HEATING_NO_SLOPE
    assert out["slope_kwh_per_k"] == 0.0


def test_too_few_clean_days() -> None:
    out = fit_heating(_linear(13, 0.9))
    assert out["status"] == HEATING_TOO_FEW_DAYS
    assert out["slope_kwh_per_k"] == 0.0 and out["days"] == 13


def test_unclean_days_not_counted() -> None:
    days = _linear(13, 0.9)
    days.append(_day(40, 5.0, None))
    days.append(_day(41, float("nan"), 9.0))
    days.append(_day(42, 5.0, float("inf")))
    out = fit_heating(days)
    assert out["status"] == HEATING_TOO_FEW_DAYS and out["days"] == 13
    days.append(_day(43, 0.0, 8.0 + 0.9 * 16.0))
    assert fit_heating(days)["status"] == HEATING_OK


def test_too_few_heating_days_gives_no_slope() -> None:
    days = [_day(i, 20.0 + i * 0.3, 8.0) for i in range(20)]
    days[0] = _day(0, 10.0, 12.0)
    assert fit_heating(days)["status"] == HEATING_NO_SLOPE


def test_synth_heating_series_within_ten_percent() -> None:
    n = 40
    load, temps, _ = make_series(n, seed=5, heat_slope_kwh_per_k=0.9)
    per_day = load.reshape(n, 96).sum(axis=1)
    days = [_day(i, float(temps[i]), float(per_day[i])) for i in range(n)]
    out = fit_heating(days)
    assert out["status"] == HEATING_OK
    assert abs(out["slope_kwh_per_k"] - 0.9) <= 0.09


def _boiler_days(n: int, with_role: bool = True, kwh_per_slot: float = 0.1):
    from custom_components.alpha_ems_manager.storage import DayRecord

    out = []
    for d in range(n):
        rec = DayRecord(day=date(2026, 1, 1) + timedelta(days=d), tz_key="UTC")
        for i in range(96):
            boiler = kwh_per_slot * (1 + d % 3) if 8 <= i < 16 else 0.0
            rec.record_interval(
                i,
                measured_kwh=0.2 + boiler,
                ev_kwh=None,
                ev_expected=False,
                role_kwh={"boiler": boiler} if with_role else {},
            )
        out.append(rec)
    return out


def test_boiler_profile_blend_shape_and_energy() -> None:
    from custom_components.alpha_ems_manager.const import (
        FORECAST_WINDOW_WEIGHTS,
        FORECAST_WINDOWS,
    )

    days = _boiler_days(30)
    profile, status = boiler_profile(days)
    assert status == BOILER_OK and len(profile) == 96
    assert all(v >= 0.0 for v in profile)
    assert all(v == 0.0 for v in profile[:8] + profile[16:])
    daily = {
        w: sum(sum(r.role_kwh["boiler"]) for r in days[-w:]) / len(days[-w:])
        for w in FORECAST_WINDOWS
    }
    weights = sum(FORECAST_WINDOW_WEIGHTS[w] for w in FORECAST_WINDOWS)
    expected = sum(FORECAST_WINDOW_WEIGHTS[w] * daily[w] for w in FORECAST_WINDOWS)
    assert math.isclose(sum(profile), expected / weights, rel_tol=0.01)


def test_boiler_profile_no_role_and_modelled() -> None:
    zeros = [0.0] * 96
    assert boiler_profile(_boiler_days(30, with_role=False)) == (zeros, BOILER_NO_ROLE)
    assert boiler_profile([]) == (zeros, BOILER_NO_ROLE)
    assert boiler_profile(_boiler_days(30), modelled=True) == (zeros, BOILER_MODELLED)


def test_boiler_subtracted_once_and_added_once() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner

    days = _boiler_days(10)
    coord = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: days),
        storage_marker=None,
    )
    view = SimpleNamespace(today=days[-1].day + timedelta(days=1))
    base = ems_runner._base_profile(coord, view, frozenset({"boiler"}))
    profile, _ = boiler_profile(days, blend_windows=(14,))
    for i in range(96):
        total = sum(r.measured[i] for r in days) / len(days)
        assert math.isclose(base[i] + profile[i], total, abs_tol=1e-9)


def test_boiler_profile_reproduces_synthetic_series() -> None:
    from custom_components.alpha_ems_manager.storage import DayRecord

    n = 28
    kwargs = {"heat_slope_kwh_per_k": 0.0, "noise_frac": 0.03}
    load, _, _ = make_series(n, 3, boiler_kwh=2.0, **kwargs)
    without, _, _ = make_series(n, 3, boiler_kwh=0.0, **kwargs)
    part = (load - without).reshape(n, 96)
    days = []
    for d in range(n):
        rec = DayRecord(day=date(2026, 3, 1) + timedelta(days=d), tz_key="UTC")
        for i in range(96):
            rec.record_interval(
                i,
                measured_kwh=float(load[d * 96 + i]),
                ev_kwh=None,
                ev_expected=False,
                role_kwh={"boiler": float(part[d, i])},
            )
        days.append(rec)
    profile, status = boiler_profile(days)
    assert status == BOILER_OK
    truth = part[-7:].mean(axis=0)
    wape = sum(abs(p - t) for p, t in zip(profile, truth, strict=True)) / truth.sum()
    assert wape < 0.15
