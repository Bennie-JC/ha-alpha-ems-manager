"""Planned against measured boiler energy and cost (pure module)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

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


def _day_inputs(**record_over: Any) -> tuple[Any, Any]:
    from types import SimpleNamespace

    prices = [0.2] * 96
    coord = SimpleNamespace(
        _prices_for_day=lambda _d, count: (prices[:count], prices[:count], "s")
    )
    record = SimpleNamespace(
        interval_count=96,
        role_kwh={"boiler": [1.0] * 96},
        boiler_planned_kwh=[0.5] * 96,
    )
    for key, value in record_over.items():
        setattr(record, key, value)
    return coord, record


def test_day_settlement_reason_per_missing_input() -> None:
    from custom_components.alpha_ems_manager.coordinator import _boiler_day_settlement

    day = date(2026, 12, 1)
    coord, record = _day_inputs(role_kwh={})
    assert _boiler_day_settlement(coord, record, day) == {
        "coverage": None,
        "reason": "no_measured_series",
    }
    coord, record = _day_inputs()
    ok = _boiler_day_settlement(coord, record, day)
    assert ok["coverage"] == 1.0 and "reason" not in ok


def test_day_settlement_error_logs_class_only_once_per_day(caplog: Any) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    def boom(*_a: Any) -> None:
        raise ValueError("sensor.secret_boiler broke")

    coord, record = _day_inputs()
    coord._prices_for_day = boom
    day = date(2026, 12, 2)
    mod._BOILER_SETTLEMENT_WARNED.discard(day.isoformat())
    with caplog.at_level("WARNING"):
        first = mod._boiler_day_settlement(coord, record, day)
        mod._boiler_day_settlement(coord, record, day)
    assert first == {"coverage": None, "reason": "error"}
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "ValueError" in warnings[0].getMessage()
    assert "sensor.secret_boiler" not in warnings[0].getMessage()


_COMPONENTS = {
    "draw": 1.0,
    "losses": 0.5,
    "heat_up": 0.25,
    "legionella_extra": 0.0,
    "element": 0.25,
    "heat_pump": 1.5,
}


def test_day_settlement_carries_components_and_keeps_totals() -> None:
    """#4900 AC-1/AC-3: the day's components ride along, every total is equal."""
    from custom_components.alpha_ems_manager.coordinator import _boiler_day_settlement

    day = date(2026, 12, 1)
    coord, record = _day_inputs()
    base = _boiler_day_settlement(coord, record, day)
    assert base["components"] is None  # a legacy day
    coord, record = _day_inputs(boiler_components=dict(_COMPONENTS))
    withc = _boiler_day_settlement(coord, record, day)
    assert withc["components"] == _COMPONENTS
    assert {k: v for k, v in withc.items() if k != "components"} == {
        k: v for k, v in base.items() if k != "components"
    }
    assert withc["planned_kwh"] == pytest.approx(96 * 0.5)


def test_components_persist_and_survive_a_store_round_trip() -> None:
    """#4900 AC-1: stored with the plan, loaded again, totals untouched."""
    from custom_components.alpha_ems_manager.storage import DayRecord

    record = DayRecord(date(2026, 12, 1), "Europe/Amsterdam", 96)
    long_style = {
        "draw_kwh_el": 1.0,
        "losses_kwh_el": 0.5,
        "heat_up_kwh_el": 0.25,
        "legionella_extra_kwh_el": 0.0,
        "element_kwh_el": 0.25,
        "heat_pump_kwh_el": 1.5,
        "planned_kwh": 2.25,
    }
    assert record.note_boiler_plan({10: 0.5}, 0, "t", long_style)
    assert record.boiler_components == _COMPONENTS
    again = DayRecord.from_dict(record.day, record.to_dict(), "Europe/Amsterdam")
    assert again.boiler_components == _COMPONENTS
    assert again.boiler_planned_kwh == record.boiler_planned_kwh
    # The first components of a day are kept; a later solve does not overwrite.
    record.note_boiler_plan({11: 0.5}, 0, "t2", {**long_style, "draw_kwh_el": 9.0})
    assert record.boiler_components["draw"] == 1.0


@pytest.mark.parametrize(
    "bad", [None, {}, {"draw": 1.0}, {**_COMPONENTS, "losses": float("nan")}]
)
def test_incomplete_or_non_finite_components_are_not_stored(bad: Any) -> None:
    from custom_components.alpha_ems_manager.storage import DayRecord

    record = DayRecord(date(2026, 12, 1), "Europe/Amsterdam", 96)
    record.note_boiler_plan({10: 0.5}, 0, "t", bad)
    assert record.boiler_components is None
    assert "bc" not in record.to_dict()


def test_legacy_record_loads_with_components_none() -> None:
    from custom_components.alpha_ems_manager.storage import DayRecord

    raw = DayRecord(date(2026, 12, 1), "Europe/Amsterdam", 96).to_dict()
    assert "bc" not in raw
    assert (
        DayRecord.from_dict(
            date(2026, 12, 1), raw, "Europe/Amsterdam"
        ).boiler_components
        is None
    )
