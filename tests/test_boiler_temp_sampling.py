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
