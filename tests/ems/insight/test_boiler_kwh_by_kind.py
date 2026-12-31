"""Boiler kWh by kind of one day (pure classifier)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.boiler_cost import (
    boiler_day_cost,
    boiler_kwh_by_kind,
)

T0 = datetime(2026, 6, 1, tzinfo=UTC)
STARTS = [T0 + timedelta(minutes=15 * i) for i in range(96)]
PRICES = [0.2] * 96


def _day() -> list[float | None]:
    kwh: list[float | None] = [0.0] * 96
    kwh[0] = 0.25 * 0.5  # 0.5 kW heat pump
    kwh[1] = 0.25 * 2.0  # 2 kW element
    kwh[2] = 0.25 * 2.0  # element power but inside a legionella window
    kwh[3] = 0.25 * 0.02  # standby
    return kwh


WINDOW = [(STARTS[2], STARTS[3])]


def test_legionella_window_energy_is_not_element_or_heat_pump() -> None:
    out = boiler_kwh_by_kind(_day(), PRICES, 96, STARTS, WINDOW)
    assert out is not None
    assert out["legionella"] == pytest.approx(0.5)
    assert out["element"] == pytest.approx(0.5)
    assert out["heat_pump"] == pytest.approx(0.125)
    assert out["unknown"] == pytest.approx(0.005)


def test_kinds_sum_to_boiler_kwh_over_the_same_quarters() -> None:
    kwh = _day()
    kwh[10] = None  # not covered: left out of both
    prices = list(PRICES)
    prices[11] = None
    kwh[11] = 3.0
    out = boiler_kwh_by_kind(kwh, prices, 96, STARTS, WINDOW)
    total = boiler_day_cost(kwh, prices, 96)[0]
    assert out is not None and total is not None
    assert sum(out.values()) == pytest.approx(total)


def test_boundaries_and_no_data() -> None:
    kwh: list[float | None] = [0.0] * 96
    kwh[0] = 0.25 * 0.05  # exactly STANDBY_KW -> unknown
    kwh[1] = 0.25 * 1.2  # exactly SPLIT_KW -> heat pump
    out = boiler_kwh_by_kind(kwh, PRICES, 96, STARTS, None)
    assert out is not None
    assert out["unknown"] > 0 and out["heat_pump"] > 0 and out["element"] == 0
    assert boiler_kwh_by_kind(kwh, None, 96, STARTS, None) is None
    assert (
        boiler_kwh_by_kind([0.1] * 10 + [None] * 86, PRICES, 96, STARTS, None) is None
    )
