"""Tests for the no-solar-no-battery reference cost."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    StepPrice,
)
from custom_components.alpha_ems_manager.ems.insight.reference_scenarios import (
    no_solar_no_battery_cost,
)

T0 = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
LOADS = [0.5, 0.4, 0.3, 0.6, 0.8, 1.0, 0.2, 0.1]
IMPORTS = [0.20, 0.22, 0.25, 0.30, 0.18, 0.15, 0.40, 0.35]


def _flows() -> list[StepFlow]:
    return [
        StepFlow(T0 + timedelta(minutes=15 * i), 0.25, load, 0.1, 0.0, 0.0, 0.0, 1.0)
        for i, load in enumerate(LOADS)
    ]


def _prices() -> list[StepPrice | None]:
    return [(p, 0.05) for p in IMPORTS]


def test_cost_is_sum_of_load_times_import_price() -> None:
    expected = sum(load * p for load, p in zip(LOADS, IMPORTS, strict=True))
    res = no_solar_no_battery_cost(_flows(), _prices())
    assert not res.incomplete
    assert res.reason == ""
    assert res.cost_eur == pytest.approx(expected)
    assert res.cost_eur == pytest.approx(0.903)


def test_baseline_load_used_when_set_else_load() -> None:
    flows = _flows()
    flows[0] = replace(flows[0], baseline_load_kwh=2.0)
    res = no_solar_no_battery_cost(flows, _prices())
    expected = sum(load * p for load, p in zip(LOADS, IMPORTS, strict=True))
    expected += (2.0 - 0.5) * 0.20
    assert res.cost_eur == pytest.approx(expected)


def test_negative_load_counts_as_zero() -> None:
    flows = _flows()
    flows[0] = replace(flows[0], baseline_load_kwh=-1.0)
    res = no_solar_no_battery_cost(flows, _prices())
    expected = sum(load * p for load, p in zip(LOADS[1:], IMPORTS[1:], strict=True))
    assert res.cost_eur == pytest.approx(expected)


def test_missing_price_is_incomplete_without_fallback() -> None:
    prices = _prices()
    prices[3] = None
    res = no_solar_no_battery_cost(_flows(), prices)
    assert res.incomplete is True
    assert res.cost_eur is None
    assert res.reason


def test_length_mismatch_is_incomplete() -> None:
    res = no_solar_no_battery_cost(_flows(), _prices()[:-1])
    assert res.incomplete is True
    assert res.cost_eur is None
    assert res.reason
