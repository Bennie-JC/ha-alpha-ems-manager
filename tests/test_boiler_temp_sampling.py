"""Boiler water temperature stored per quarter through the real ``_ingest``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.quarter import QuarterResult
from custom_components.alpha_ems_manager.storage import index_for_start_utc

START = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
SENSOR = "sensor.boiler_water_temp"


def _house(count: int = 1) -> list[QuarterResult]:
    return [
        QuarterResult(
            start_utc=START + timedelta(minutes=15 * i),
            day=START.date(),
            slot=40 + i,
            energy_kwh=1.0,
            coverage=1.0,
        )
        for i in range(count)
    ]


def _ingest(coordinator, monkeypatch, state, entity=SENSOR, count=1):
    object.__setattr__(coordinator.config, "boiler_temperature_entity", entity)
    if state is not None:
        coordinator.hass.states.async_set(SENSOR, state)
    coordinator._ingest(_house(count), [])
    record = coordinator.store.get_or_create(
        START.date(), dt_util.get_default_time_zone()
    )
    first = index_for_start_utc(START.date(), START, record.tz)
    return record, first


def test_closing_quarter_stores_the_temperature(
    setup_integration: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, i = _ingest(setup_integration.runtime_data, monkeypatch, "54.26")
    assert record.boiler_temp_c[i] == 54.3


@pytest.mark.parametrize(
    "state", [None, "unavailable", "unknown", "hot", "nan", "inf", ""]
)
def test_unusable_state_stores_nothing(
    setup_integration: MockConfigEntry, monkeypatch: pytest.MonkeyPatch, state
) -> None:
    record, i = _ingest(setup_integration.runtime_data, monkeypatch, state)
    assert record.boiler_temp_c[i] is None
    assert "bt" not in record.to_dict()


def test_no_sensor_configured_leaves_record_without_field(
    setup_integration: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, i = _ingest(setup_integration.runtime_data, monkeypatch, "55", entity="")
    assert record.boiler_temp_c[i] is None
    assert "bt" not in record.to_dict()


def test_backfilled_quarter_stores_no_temperature(
    setup_integration: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, i = _ingest(setup_integration.runtime_data, monkeypatch, "55", count=2)
    assert record.boiler_temp_c[i] is None
    assert record.boiler_temp_c[i + 1] == 55.0


def test_sampling_rejects_a_lone_false_reading_through_the_shared_filter(
    setup_integration: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    for value in ("48", "48.2", "47.9"):
        coordinator.hass.states.async_set(SENSOR, value)
        assert coordinator._read_boiler_temp_c() == float(value)
    coordinator.hass.states.async_set(SENSOR, "60")
    assert coordinator._read_boiler_temp_c() == 47.9
    # the runner path reads the very same instance
    assert coordinator.filtered_boiler_temp_c(SENSOR) == 47.9
    assert coordinator.boiler_temp_filter.value == 47.9


def test_comfort_counter_counts_accepted_samples_only(
    setup_integration: MockConfigEntry,
) -> None:
    """A held-back jump outlier credits neither covered nor below seconds."""
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    # Three distinct samples fill the filter window, then 51 -> 20 is a jump.
    series = [50.0, 50.5, 51.0, 20.0, 40.0]
    for minute, value in enumerate(series):
        coordinator.hass.states.async_set(SENSOR, str(value))
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    record = coordinator.store.days[dt_util.as_local(start).date()]
    # Credits start at the 2nd accepted sample: minutes 1 and 2 (60 s each, ~50 C);
    # the 20 C outlier at minute 3 is held back; 40 C at minute 4 is held back too.
    assert record.comfort_covered_s == 120.0
    assert record.comfort_below_s == 0.0
    assert record.to_dict()["cc"] == 120.0


def test_comfort_counter_counts_below_t_min_and_caps_gaps(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    for minute, value in ((0, 44.0), (1, 44.0), (11, 44.0)):
        coordinator.hass.states.async_set(SENSOR, str(value))
        coordinator.hass.states.async_set(SENSOR, str(value + minute / 100))
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    record = coordinator.store.days[dt_util.as_local(start).date()]
    # 60 s, then a 10 minute silence capped at 120 s: all of it under t_min 45.
    assert record.comfort_covered_s == 180.0
    assert record.comfort_below_s == 180.0


def test_comfort_counter_ignores_a_missing_sensor(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", "")
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    for minute in range(3):
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    day = dt_util.as_local(start).date()
    record = coordinator.store.days.get(day)
    assert record is None or record.comfort_covered_s is None


def test_legacy_day_record_loads_without_comfort_fields() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.storage import DayRecord

    legacy = {"tz": "UTC", "n": 96, "m": [0.1] * 96}
    record = DayRecord.from_dict(date(2026, 6, 1), legacy, "UTC")
    assert record is not None
    assert record.comfort_covered_s is None and record.comfort_below_s is None
    assert "cc" not in record.to_dict()
    record.note_comfort(100.0, 40.0)
    again = DayRecord.from_dict(date(2026, 6, 1), record.to_dict(), "UTC")
    assert (again.comfort_covered_s, again.comfort_below_s) == (100.0, 40.0)
    junk = DayRecord.from_dict(date(2026, 6, 1), {**legacy, "cc": "x", "cb": -1}, "UTC")
    assert junk is not None and junk.comfort_covered_s is None


def test_comfort_counter_silent_sensor_adds_no_coverage(
    setup_integration: MockConfigEntry,
) -> None:
    """Unchanged state and stamp over many ticks credit nothing after the last
    new accepted sample, even when another caller fed that sample first."""
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    for minute, value in enumerate((50.0, 50.5, 51.0)):
        coordinator.hass.states.async_set(SENSOR, str(value))
        # The quarter-close and runner paths read the sensor too.
        coordinator.filtered_boiler_temp_c(SENSOR)
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    record = coordinator.store.days[dt_util.as_local(start).date()]
    assert record.comfort_covered_s == 120.0
    for minute in range(3, 33):
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    assert record.comfort_covered_s == 120.0
    assert record.comfort_below_s == 0.0


def test_comfort_counter_held_back_distinct_sample_is_not_credited(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "boiler_temperature_entity", SENSOR)
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    for minute, value in enumerate((50.0, 50.5, 51.0, 20.0)):
        coordinator.hass.states.async_set(SENSOR, str(value))
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    record = coordinator.store.days[dt_util.as_local(start).date()]
    assert record.comfort_covered_s == 120.0
    for minute in range(4, 10):  # the held-back 20 C state stays, unchanged
        coordinator._note_boiler_comfort(start + timedelta(minutes=minute))
    assert record.comfort_covered_s == 120.0
    assert record.comfort_below_s == 0.0
