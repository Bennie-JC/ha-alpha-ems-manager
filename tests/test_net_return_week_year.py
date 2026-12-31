"""Net return this week / this year (#4876).

Mode: shadow. The two sensors only read the sealed days and the open day's
realised cash; nothing feeds the plan, the optimizer or dispatch. The night
comparison at the bottom (``net_week_eur``) shows the executed battery plan is
unchanged by the new accounting.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import CURRENCY_EURO, EntityCategory

from custom_components.alpha_ems_manager.ems.insight.snapshot import InsightSnapshot
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.sensor import SENSORS, AlphaEmsSensor

from .test_investment_plan_unchanged import _night_problem, _wear

AMS = ZoneInfo("Europe/Amsterdam")
NG = {d.key: d for d in SENSORS if d.key.startswith("ng_net_return")}


def _day(date: str, cash: float, soc: float | None = 0.1, incomplete: float = 0.0):
    """A sealed day whose realised cash is exactly ``cash`` (wear -0.25)."""
    return SealedDay(
        date, cash - 0.5 + 0.25, 0.5, -0.25, soc, None, 96, incomplete, incomplete == 0
    )


def _acc(*days: SealedDay) -> NetReturnAccumulator:
    acc = NetReturnAccumulator()
    acc._sealed_days = list(days)
    return acc


def _dates(first: str, last: str) -> list[str]:
    start = datetime.fromisoformat(first)
    n = (datetime.fromisoformat(last) - start).days
    return [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n + 1)]


def test_week_and_year_are_sealed_days_plus_the_open_day() -> None:
    # Wed 2026-06-17 noon: week starts Mon 06-15.
    days = [_day(d, 1.0) for d in _dates("2026-06-13", "2026-06-16")]
    days += [_day("2026-01-05", 10.0)]
    out = _acc(*days).period_totals(
        datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, 0.5, 3.0, 0.2
    )
    # Week: 06-15 and 06-16 (the 13th and 14th are last week) + open day.
    assert out["net_week_eur"] == pytest.approx(2.0 + 0.5)
    assert out["net_year_eur"] == pytest.approx(4.0 + 10.0 + 0.5)
    assert out["net_week_reset"] == datetime(2026, 6, 15, tzinfo=AMS)
    assert out["net_year_reset"] == datetime(2026, 1, 1, tzinfo=AMS)
    assert out["incomplete_minutes_week"] == 3.0
    assert out["soc_revaluation_week_eur"] == pytest.approx(0.2 + 0.2)
    assert out["soc_revaluation_year_eur"] == pytest.approx(0.1 * 5 + 0.2)


def test_the_open_day_is_counted_once_even_if_it_is_also_sealed() -> None:
    out = _acc(_day("2026-06-17", 9.0)).period_totals(
        datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, 0.5
    )
    assert out["net_week_eur"] == pytest.approx(0.5)


def test_unknown_soc_of_a_sealed_day_makes_the_revaluation_unknown() -> None:
    out = _acc(_day("2026-06-16", 1.0, soc=None)).period_totals(
        datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, 0.5, 0.0, 0.1
    )
    assert out["net_week_eur"] == pytest.approx(1.5)
    assert out["soc_revaluation_week_eur"] is None


def test_no_day_at_all_is_none_not_zero() -> None:
    out = _acc().period_totals(datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, None)
    assert out["net_week_eur"] is None and out["net_year_eur"] is None
    only_sealed = _acc(_day("2026-06-16", 1.0)).period_totals(
        datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, None
    )
    assert only_sealed["net_week_eur"] == pytest.approx(1.0)


def test_week_across_the_spring_dst_change() -> None:
    # DST starts Sun 2026-03-29; the week runs Mon 03-23 .. Sun 03-29.
    days = [_day(d, 1.0) for d in _dates("2026-03-20", "2026-03-28")]
    now = datetime(2026, 3, 29, 12, 0, tzinfo=AMS)  # CEST, after the change
    out = _acc(*days).period_totals(now, AMS, 0.5)
    assert out["net_week_reset"] == datetime(2026, 3, 23, tzinfo=AMS)
    assert out["net_week_reset"].utcoffset() == timedelta(hours=1)
    assert out["net_week_eur"] == pytest.approx(6.0 + 0.5)  # 03-23 .. 03-28


def test_week_across_the_autumn_dst_change() -> None:
    # DST ends Sun 2026-10-25 (25 h); Monday 10-19 is still CEST.
    days = [_day(d, 1.0) for d in _dates("2026-10-17", "2026-10-24")]
    now = datetime(2026, 10, 25, 23, 30, tzinfo=AMS)
    out = _acc(*days).period_totals(now, AMS, 0.5)
    assert out["net_week_reset"] == datetime(2026, 10, 19, tzinfo=AMS)
    assert out["net_week_reset"].utcoffset() == timedelta(hours=2)
    assert out["net_week_eur"] == pytest.approx(6.0 + 0.5)


def test_week_spanning_the_year_start_splits_week_and_year() -> None:
    # 2027-01-01 is a Friday: the week of Sun 2027-01-03 starts Mon 2026-12-28.
    days = [_day(d, 1.0) for d in _dates("2026-12-20", "2027-01-02")]
    out = _acc(*days).period_totals(datetime(2027, 1, 3, 12, 0, tzinfo=AMS), AMS, 0.5)
    assert out["net_week_reset"] == datetime(2026, 12, 28, tzinfo=AMS)
    assert out["net_year_reset"] == datetime(2027, 1, 1, tzinfo=AMS)
    assert out["net_week_eur"] == pytest.approx(6.0 + 0.5)  # 12-28 .. 01-02
    assert out["net_year_eur"] == pytest.approx(2.0 + 0.5)  # 01-01, 01-02


@pytest.mark.parametrize("hour", [0, 1, 10])
def test_on_1_january_the_year_is_the_open_day_only(hour: int) -> None:
    days = [_day(d, 1.0) for d in _dates("2026-12-20", "2026-12-31")]
    out = _acc(*days).period_totals(datetime(2027, 1, 1, hour, 5, tzinfo=AMS), AMS, 0.5)
    assert out["net_year_eur"] == pytest.approx(0.5)
    assert out["net_week_eur"] == pytest.approx(4.0 + 0.5)  # Thu 12-28 .. 12-31


def test_totals_cycle_publishes_the_period_fields() -> None:
    """Through the real ``add`` path: week = sealed days + the open day's cash."""
    now = datetime(2026, 6, 17, 10, 0, tzinfo=UTC)
    acc = _acc(_day("2026-06-15", 1.0), _day("2026-06-16", 2.0))
    flows = SimpleNamespace(
        house_load_w=1000.0,
        pv_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
    )
    acc.add(now - timedelta(minutes=5), flows, 5.0, (0.3, 0.1), AMS, 0.0)
    acc.add(now, flows, 5.0, (0.3, 0.1), AMS, 0.0)
    fields = acc.snapshot_fields()
    today = fields["net_today"]
    assert today is not None
    assert fields["net_week_eur"] == pytest.approx(3.0 + today.realized_eur)
    assert fields["net_year_eur"] == pytest.approx(3.0 + today.realized_eur)
    assert fields["net_week_reset"] == datetime(2026, 6, 15, tzinfo=AMS)


def _sensor(key: str, **over) -> AlphaEmsSensor:
    base = {
        "plan_horizon_end": None,
        "plan_horizon_h": 24.0,
        "next_action": None,
        "next_action_reason": None,
        "plan_net_cost_eur": None,
        "plan_terminal_value_eur": None,
        "solve_time_ms": None,
        "active_strategy": "lp",
        "fallback_reason": None,
        "net_today_eur": 0.5,
        "net_month_eur": 4.0,
    }
    coordinator = SimpleNamespace(
        insight=InsightSnapshot(**{**base, **over}),
        battery_plan=None,
        hass=SimpleNamespace(data={}),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    return AlphaEmsSensor(coordinator, NG[key])


@pytest.mark.parametrize(
    ("key", "field"),
    [("ng_net_return_week", "week"), ("ng_net_return_year", "year")],
)
def test_sensor_shape_state_and_attributes(key: str, field: str) -> None:
    reset = datetime(2026, 6, 15, tzinfo=AMS)
    sensor = _sensor(
        key,
        **{
            f"net_{field}_eur": 2.5,
            f"net_{field}_reset": reset,
            f"incomplete_minutes_{field}": 7.0,
            f"soc_revaluation_{field}_eur": 0.3,
        },
    )
    desc = NG[key]
    assert desc.native_unit_of_measurement == CURRENCY_EURO
    assert desc.device_class == SensorDeviceClass.MONETARY
    assert desc.state_class == SensorStateClass.TOTAL
    assert desc.entity_category == EntityCategory.DIAGNOSTIC
    assert desc.entity_registry_enabled_default is not False
    assert sensor.native_value == 2.5
    assert sensor.last_reset == reset
    attrs = sensor.extra_state_attributes
    assert attrs["incomplete_minutes"] == 7.0
    assert attrs["soc_revaluation_eur"] == 0.3
    assert attrs["baseline"] == "house_without_battery"
    assert attrs["basis"] == "sealed_days+open_day"
    assert attrs["wear_basis"] == "sealed_per_day+open_day_cash"


def test_month_sensor_keeps_its_own_basis() -> None:
    attrs = _sensor("ng_net_return_month").extra_state_attributes
    assert attrs["wear_basis"] == "sealed_per_day+current_rate_open_days"
    assert "basis" not in attrs


def test_night_plan_unchanged_by_net_week_eur_accounting() -> None:
    """Mode: shadow. Same night problem, same rows with or without the totals."""
    before = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    out = _acc(_day("2026-06-16", 1.0)).period_totals(
        datetime(2026, 6, 17, 10, 0, tzinfo=UTC), AMS, 0.5
    )
    assert out["net_week_eur"] == pytest.approx(1.5)
    after = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
