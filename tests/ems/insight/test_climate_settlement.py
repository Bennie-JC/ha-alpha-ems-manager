"""Pure shadow settlement of a climate room (#4093)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.climate_settlement import (
    settle_room_day,
    settle_room_window,
)

DAY = 1440 * 20000


def _day(planned: float | None, measured: float | None, price: float | None = 0.2):
    qs = range(DAY, DAY + 96 * 15, 15)
    return [
        {"q": q, "c": "climate", "rm": "a", "wk": planned, "ak": measured, "p": price}
        for q in qs
    ]


def test_day_with_plan_meter_and_prices_is_filled() -> None:
    out = settle_room_day({0: 0.5, 1: 0.5}, {0: 0.4, 1: 0.6}, {0: 0.2, 1: 0.3})
    assert out["planned_kwh"] == pytest.approx(1.0)
    assert out["measured_kwh"] == pytest.approx(1.0)
    assert out["planned_eur"] == pytest.approx(0.25)
    assert out["measured_eur"] == pytest.approx(0.26)
    assert out["delta_eur"] == pytest.approx(0.01)
    assert out["reasons"] == []


def test_planning_off_has_no_planned_side_but_keeps_measured() -> None:
    out = settle_room_day({}, {0: 0.4}, {0: 0.2}, planning_on=False)
    assert out["planned_kwh"] is out["planned_eur"] is out["delta_eur"] is None
    assert out["measured_kwh"] == pytest.approx(0.4)
    assert out["reasons"] == ["planning_off"]


def test_no_meter_is_none_never_zero() -> None:
    out = settle_room_day({0: 0.5}, {}, {0: 0.2}, meter=False)
    assert out["measured_kwh"] is out["measured_eur"] is out["delta_eur"] is None
    assert "no_energy_meter" in out["reasons"]


def test_no_prices_keeps_kwh_and_drops_eur() -> None:
    out = settle_room_day({0: 0.5}, {0: 0.4}, {})
    assert out["measured_kwh"] == pytest.approx(0.4)
    assert out["measured_eur"] is out["planned_eur"] is out["delta_eur"] is None
    assert "no_prices" in out["reasons"]


def test_window_sums_only_covered_days() -> None:
    rows = _day(0.1, 0.2) + [
        {**r, "q": r["q"] + 1440, "ak": None} for r in _day(0.1, 0.2)
    ]
    out = settle_room_window(rows, planning_on=True, meter=True)
    assert out.days_with_coverage == 1
    assert out.measured_kwh == pytest.approx(96 * 0.2)
    assert out.planned_kwh == pytest.approx(96 * 0.1)
    assert out.delta_eur == pytest.approx(96 * 0.1 * 0.2)
    assert out.reasons == ()


def test_window_without_rows_or_meter_reports_reasons_not_zero() -> None:
    empty = settle_room_window([], planning_on=False, meter=True).as_dict()
    assert empty["measured_kwh"] is None and empty["days_with_coverage"] == 0
    assert empty["reasons"] == ["planning_off", "no_coverage"]
    nometer = settle_room_window(
        _day(None, None), planning_on=True, meter=False
    ).as_dict()
    assert nometer["measured_kwh"] is None
    assert nometer["reasons"] == ["no_energy_meter"]


def test_window_ignores_days_older_than_seven() -> None:
    old = [{**r, "q": r["q"] - 8 * 1440} for r in _day(0.1, 0.2)]
    out = settle_room_window(old + _day(0.1, 0.2), planning_on=True, meter=True)
    assert out.days_with_coverage == 1
