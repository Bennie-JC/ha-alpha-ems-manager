"""Feeding finalised quarters into the EMS-NG load learner."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_history import (
    ISSUED_CAP,
    FixedSeriesForecaster,
    history_from_days,
    issued_base_by_quarter,
)
from custom_components.alpha_ems_manager.forecast import DayForecast
from custom_components.alpha_ems_manager.quarter import QuarterResult
from custom_components.alpha_ems_manager.storage import (
    DayRecord,
    interval_start_utc,
)

TZ = ZoneInfo("Europe/Amsterdam")


def _day(day: date, measured, ev=None, ev_expected=False) -> DayRecord:
    n = len(measured)
    return DayRecord(
        day=day,
        tz_key="Europe/Amsterdam",
        interval_count=n,
        measured=list(measured),
        ev=list(ev) if ev is not None else [None] * n,
        ev_expected=[ev_expected] * n,
        soc=[None] * n,
        pv=[None] * n,
        grid_import=[None] * n,
        grid_export=[None] * n,
    )


def test_history_is_finalised_days_only_ascending_without_none_and_ev() -> None:
    d1, d2, today = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3)
    a = _day(
        d1, [1.0, None, 0.5, 2.0] + [0.1] * 92, ev=[0.4, None, 0.9, None] + [None] * 92
    )
    b = _day(d2, [0.3] * 96)
    open_day = _day(today, [9.0] * 96)
    history = history_from_days([b, open_day, a], today, TZ)
    assert len(history) == 3 + 92 + 96
    stamps = [ts for ts, _ in history]
    assert stamps == sorted(stamps)
    assert all(ts.tzinfo is not None for ts in stamps)
    assert not any(ts >= interval_start_utc(today, 0, TZ) for ts in stamps)
    assert history[0] == (interval_start_utc(d1, 0, TZ), pytest.approx(0.6))
    # EV above the measured value never goes negative; missing EV counts as 0.
    assert history[1] == (interval_start_utc(d1, 2, TZ), 0.0)
    assert history[2] == (interval_start_utc(d1, 3, TZ), 2.0)


def test_ev_expected_without_reading_is_skipped() -> None:
    rec = _day(date(2026, 6, 1), [1.0] * 96, ev_expected=True)
    assert history_from_days([rec], date(2026, 6, 2), TZ) == []


def test_fixed_series_forecaster_ignores_history() -> None:
    with pytest.raises(ValueError, match="no series"):
        FixedSeriesForecaster(None).forecast([], datetime(2026, 1, 1, tzinfo=UTC), 1)


def test_issued_base_by_quarter_maps_utc_starts_and_caps() -> None:
    today = DayForecast(
        day=date(2026, 6, 1),
        day_type="weekday",
        interval_count=96,
        intervals=[None, 0.2] + [0.3] * 94,
    )
    tomorrow = DayForecast(
        day=date(2026, 6, 2),
        day_type="weekday",
        interval_count=96,
        intervals=[0.4] * 96,
    )
    view = type("V", (), {"baseline_today": today, "forecast_tomorrow": tomorrow})()
    issued = issued_base_by_quarter(view, TZ)
    assert len(issued) == 191 and len(issued) <= ISSUED_CAP
    assert interval_start_utc(date(2026, 6, 1), 0, TZ) not in issued
    assert issued[interval_start_utc(date(2026, 6, 1), 1, TZ)] == 0.2
    assert issued[interval_start_utc(date(2026, 6, 2), 5, TZ)] == 0.4
    big = DayForecast(
        day=date(2026, 6, 1),
        day_type="weekday",
        interval_count=300,
        intervals=[1.0] * 300,
    )
    view = type("V", (), {"baseline_today": big, "forecast_tomorrow": None})()
    assert len(issued_base_by_quarter(view, TZ)) == ISSUED_CAP


def _quarter(kwh: float = 0.5) -> QuarterResult:
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)  # a Monday
    return QuarterResult(
        start_utc=start, day=start.date(), slot=40, energy_kwh=kwh, coverage=1.0
    )


def test_ingest_teaches_the_load_learner(setup_integration: MockConfigEntry) -> None:
    coordinator = setup_integration.runtime_data
    q = _quarter()
    coordinator._ems_issued_load = {q.start_utc: 0.4}
    assert coordinator.ems_learned.load == {}
    coordinator._ingest([q], [])
    load = coordinator.ems_learned.load
    local = q.start_utc.astimezone(dt_util.get_default_time_zone())
    bucket = local.hour + (24 if local.weekday() >= 5 else 0)
    assert sum(load["count"]) == 1 and load["count"][bucket] == 1
    assert len(load["errors"]) == 1
    # Round trip through the persisted form.
    assert LearnedState.from_dict(coordinator.ems_learned.to_dict()).load == load
    # A second quarter continues from the stored state.
    q2 = QuarterResult(
        start_utc=q.start_utc + timedelta(minutes=15),
        day=q.day,
        slot=41,
        energy_kwh=0.3,
        coverage=1.0,
    )
    coordinator._ems_issued_load[q2.start_utc] = 0.4
    coordinator._ingest([q2], [])
    assert sum(coordinator.ems_learned.load["count"]) == 2
    assert len(coordinator.ems_learned.load["errors"]) == 2


def test_quarter_without_issued_value_leaves_load_unchanged(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator._ems_issued_load = {}
    coordinator._ingest([_quarter()], [])
    assert coordinator.ems_learned.load == {}


def test_tiny_issued_value_is_not_learned(setup_integration: MockConfigEntry) -> None:
    coordinator = setup_integration.runtime_data
    q = _quarter()
    coordinator._ems_issued_load = {q.start_utc: 0.01}
    coordinator._ingest([q], [])
    assert sum(coordinator.ems_learned.load.get("count", [0])) == 0


def test_raising_learner_is_logged_and_quarter_still_filed(
    setup_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(module.BiasCorrectedLoadForecaster, "record", boom)
    coordinator = setup_integration.runtime_data
    q = _quarter()
    coordinator._ems_issued_load = {q.start_utc: 0.4}
    with caplog.at_level(logging.WARNING):
        coordinator._ingest([q], [])
    assert "EMS load learner update failed" in caplog.text
    assert coordinator.ems_learned.load == {}
    record = coordinator.store.days[q.day]
    assert any(v is not None for v in record.measured)
