"""Planned against measured boiler energy and cost (pure module)."""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import boiler_settlement
from custom_components.alpha_ems_manager.ems.insight.boiler_settlement import (
    settle_boiler_day,
)


def test_equal_series_give_zero_delta() -> None:
    kwh = [0.5, 0.0, 1.0, 0.25] * 24
    price = [0.10, 0.20, 0.30, 0.40] * 24
    got = settle_boiler_day(kwh, list(kwh), price, 96)
    assert got.delta_kwh == pytest.approx(0.0)
    assert got.delta_eur == pytest.approx(0.0)
    assert got.planned_eur == pytest.approx(got.measured_eur)
    assert got.overlap_kwh == pytest.approx(got.planned_kwh)
    assert all(r.delta_eur == pytest.approx(0.0) for r in got.rows)


def test_per_quarter_cost_is_kwh_times_that_quarters_price() -> None:
    planned = [1.0, 0.0, 0.5, 2.0] * 24
    measured = [0.5, 1.0, 0.5, 1.0] * 24
    price = [0.11, 0.23, 0.37, 0.05] * 24
    got = settle_boiler_day(planned, measured, price, 96)
    first = got.rows[:4]
    assert [r.planned_eur for r in first] == pytest.approx(
        [1.0 * 0.11, 0.0, 0.5 * 0.37, 2.0 * 0.05]
    )
    assert [r.measured_eur for r in first] == pytest.approx(
        [0.5 * 0.11, 1.0 * 0.23, 0.5 * 0.37, 1.0 * 0.05]
    )
    assert [r.delta_eur for r in first] == pytest.approx(
        [-0.5 * 0.11, 0.23, 0.0, -1.0 * 0.05]
    )
    assert got.planned_eur == pytest.approx(24 * (0.11 + 0.5 * 0.37 + 0.1))
    assert got.measured_eur == pytest.approx(24 * (0.055 + 0.23 + 0.185 + 0.05))
    # overlap: min per quarter = 0.5, 0, 0.5, 1.0
    assert got.overlap_kwh == pytest.approx(24 * 2.0)
    assert got.planned_kwh == pytest.approx(24 * 3.5)
    assert got.measured_kwh == pytest.approx(24 * 3.0)
    assert got.delta_kwh == pytest.approx(-24 * 0.5)
    assert got.summary()["reference"] == "reference_measured"


def test_below_coverage_every_field_is_none() -> None:
    price = [0.2] * 100
    plan = [1.0] * 100
    ok = settle_boiler_day(plan, [1.0] * 80 + [None] * 20, price, 100)
    assert ok.coverage == pytest.approx(0.8)
    assert ok.delta_eur == pytest.approx(0.0)
    bad = settle_boiler_day(plan, [1.0] * 79 + [None] * 21, price, 100)
    summary = bad.summary()
    assert all(v is None for k, v in summary.items() if k != "reference")
    assert all(
        v is None
        for r in bad.rows
        for v in (r.planned_kwh, r.measured_kwh, r.planned_eur, r.delta_eur)
    )
    # A gap in the plan or in the prices counts the same way.
    assert (
        settle_boiler_day([1.0] * 79 + [None] * 21, plan, price, 100).delta_eur is None
    )
    assert (
        settle_boiler_day(plan, plan, [0.2] * 79 + [None] * 21, 100).delta_eur is None
    )


@pytest.mark.parametrize(
    "inputs", [(None, [1.0], [0.1]), ([1.0], None, [0.1]), ([1.0], [1.0], None)]
)
def test_missing_series_gives_none(inputs) -> None:
    got = settle_boiler_day(*inputs, 1)
    assert got.planned_eur is None and got.coverage is None


@pytest.mark.parametrize("quarters", [92, 100])
def test_dst_days(quarters: int) -> None:
    got = settle_boiler_day(
        [0.5] * quarters, [0.25] * quarters, [0.2] * quarters, quarters
    )
    assert len(got.rows) == quarters
    assert got.planned_kwh == pytest.approx(0.5 * quarters)
    assert got.measured_eur == pytest.approx(0.05 * quarters)
    assert got.delta_eur == pytest.approx(-0.05 * quarters)
    assert got.coverage == pytest.approx(1.0)


def test_no_supplier_sensor_is_read() -> None:
    root = Path(boiler_settlement.__file__).parents[2]
    text = Path(boiler_settlement.__file__).read_text()
    assert "hass" not in text and "states" not in text and "sensor." not in text
    coordinator = (root / "coordinator.py").read_text()
    start = coordinator.index("def _boiler_day_settlement(")
    body = coordinator[start : coordinator.index("def _day_ev_kwh(", start)]
    assert "_prices_for_day" in body
    assert "hass.states" not in body and "async_get" not in body
