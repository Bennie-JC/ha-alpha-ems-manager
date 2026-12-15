"""Tests for the heating component fit."""

from __future__ import annotations

import math
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.load_components import (
    HEATING_NO_SLOPE,
    HEATING_OK,
    HEATING_TOO_FEW_DAYS,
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
