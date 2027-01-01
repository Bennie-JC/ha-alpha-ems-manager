"""The grid- and PV-charged battery energy sensors (#5484)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    SENSOR_BATTERY_GRID_CHARGED_TODAY,
    SENSOR_BATTERY_PV_CHARGED_TODAY,
)

TODAY = "2027-01-01"
DESCRIPTIONS = {d.key: d for d in sensor_module.SENSORS}
GRID = DESCRIPTIONS[SENSOR_BATTERY_GRID_CHARGED_TODAY]
PV = DESCRIPTIONS[SENSOR_BATTERY_PV_CHARGED_TODAY]

# Literal counter readings of the inverter's "grid charged" counter.
COUNTER_DAY_START_KWH = 100.0
COUNTER_DAY_END_KWH = 112.0
COUNTER_DELTA_KWH = COUNTER_DAY_END_KWH - COUNTER_DAY_START_KWH


def _entry(grid, pv, recorded=96, expected=96, date=TODAY) -> dict:
    return {
        "date": date,
        "grid_charge_kwh": grid,
        "pv_charge_kwh": pv,
        "quarters_recorded": recorded,
        "quarters_expected": expected,
    }


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    """Pin the local 'today' so the tests never depend on the real clock."""
    from datetime import datetime

    fixed = datetime(2027, 1, 1, 12, 0, tzinfo=dt_util.get_default_time_zone())
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: fixed)


def _patch_days(monkeypatch, days) -> SimpleNamespace:
    monkeypatch.setattr(
        sensor_module, "_battery_flow_register_block", lambda c: {"days": days}
    )
    return SimpleNamespace()


def test_reports_grid_and_pv_kwh_with_attributes(monkeypatch) -> None:
    coordinator = _patch_days(monkeypatch, [_entry(12.0, 8.0, 48, 96)])
    assert GRID.value_fn(coordinator) == 12.0
    assert PV.value_fn(coordinator) == 8.0
    for description in (GRID, PV):
        attrs = description.attributes_fn(coordinator)
        assert attrs["label"] == "estimated"
        assert attrs["coverage_ratio"] == 0.5


def test_only_todays_entry_is_used(monkeypatch) -> None:
    coordinator = _patch_days(
        monkeypatch,
        [_entry(99.0, 99.0, date="2026-12-31"), _entry(3.0, 4.0)],
    )
    assert GRID.value_fn(coordinator) == 3.0
    assert PV.value_fn(coordinator) == 4.0


YESTERDAY = "2026-12-31"


@pytest.mark.parametrize(
    "days",
    [
        [_entry(7.0, 5.0, date=YESTERDAY)],  # rollover: newest entry is yesterday
        [_entry(1.0, 1.0, date="2026-12-30"), _entry(7.0, 5.0, date=YESTERDAY)],
        [_entry(None, None, 0, 96)],  # today's entry, no quarter recorded
        [_entry(0.0, 0.0, 0, 96)],
    ],
)
def test_rollover_and_no_recorded_quarter_is_zero(monkeypatch, days) -> None:
    coordinator = _patch_days(monkeypatch, days)
    assert GRID.value_fn(coordinator) == 0.0
    assert PV.value_fn(coordinator) == 0.0
    attrs = GRID.attributes_fn(coordinator)
    assert attrs["label"] == "estimated"
    assert attrs["quarters_recorded"] == 0
    if days[-1]["date"] == YESTERDAY:  # no entry for today: no coverage figure
        assert attrs["coverage_ratio"] is None


@pytest.mark.parametrize(
    "days",
    [
        [],
        [_entry(1.0, 1.0, date="2026-12-29")],  # stale: three days old
        [_entry(1.0, 1.0, date="2026-12-30")],  # stale: two days old
        [_entry(1.0, 1.0, date="not-a-date")],
        [{"grid_charge_kwh": 1.0}, "junk"],
    ],
)
def test_empty_or_stale_register_is_unknown(monkeypatch, days) -> None:
    coordinator = _patch_days(monkeypatch, days)
    assert GRID.value_fn(coordinator) is None
    assert PV.value_fn(coordinator) is None
    assert GRID.attributes_fn(coordinator)["label"] == "estimated"


def test_value_steps_across_the_day_rollover(monkeypatch) -> None:
    """23:00:00Z on 2027-01-01 is local midnight: value, then 0, then a sample."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    clock = {"now": datetime(2027, 1, 1, 22, 59, tzinfo=UTC).astimezone(tz)}
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: clock["now"])
    days = [_entry(7.0, 5.0, 96, 96, date="2027-01-01")]
    coordinator = _patch_days(monkeypatch, days)

    assert GRID.value_fn(coordinator) == 7.0  # yesterday's (still today) value

    clock["now"] = datetime(2027, 1, 1, 23, 0, 0, tzinfo=UTC).astimezone(tz)
    assert clock["now"].date().isoformat() == "2027-01-02"
    assert GRID.value_fn(coordinator) == 0.0
    assert PV.value_fn(coordinator) == 0.0

    days.append(_entry(0.25, 0.5, 1, 96, date="2027-01-02"))
    assert GRID.value_fn(coordinator) == 0.25
    assert PV.value_fn(coordinator) == 0.5


def test_a_failing_register_block_is_unknown(monkeypatch) -> None:
    def boom(_coordinator):
        raise RuntimeError("no store")

    monkeypatch.setattr(sensor_module, "_battery_flow_register_block", boom)
    assert GRID.value_fn(SimpleNamespace()) is None
    assert PV.value_fn(SimpleNamespace()) is None
    assert GRID.attributes_fn(SimpleNamespace())["coverage_ratio"] is None


def test_default_block_delegates_to_diagnostics(monkeypatch) -> None:
    """Without a patch the wrapper reaches the real diagnostics function."""
    from custom_components.alpha_ems_manager import diagnostics

    seen = []
    monkeypatch.setattr(
        diagnostics,
        "_battery_flow_register_block",
        lambda c: seen.append(c) or {"days": [_entry(1.5, 2.5)]},
    )
    coordinator = SimpleNamespace()
    assert GRID.value_fn(coordinator) == 1.5
    assert seen == [coordinator]


def _within_two_percent(state: float, reference: float) -> bool:
    return abs(state - reference) <= 0.02 * reference


def test_state_matches_inverter_counter_delta(monkeypatch) -> None:
    coordinator = _patch_days(monkeypatch, [_entry(12.0, 8.0)])
    assert COUNTER_DELTA_KWH == 12.0
    assert _within_two_percent(GRID.value_fn(coordinator), COUNTER_DELTA_KWH)


def test_the_two_percent_check_detects_a_mismatch(monkeypatch) -> None:
    coordinator = _patch_days(monkeypatch, [_entry(11.0, 8.0)])
    assert not _within_two_percent(GRID.value_fn(coordinator), COUNTER_DELTA_KWH)
