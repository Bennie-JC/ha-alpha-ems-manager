"""The inverter's discharge cutoff is read as percent only, never raising."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    read_discharge_cutoff_percent,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)


@pytest.mark.parametrize(
    ("state", "attrs", "expected"),
    [
        ("12", {"unit_of_measurement": "%"}, 12.0),
        ("12", {}, 12.0),
        ("unavailable", {"unit_of_measurement": "%"}, None),
        ("unknown", {}, None),
        ("abc", {}, None),
        ("500", {"unit_of_measurement": "W"}, None),  # a non-percent unit
        ("0.12", {"unit_of_measurement": "kWh"}, None),
        ("150", {"unit_of_measurement": "%"}, None),
        ("-3", {"unit_of_measurement": "%"}, None),
    ],
)
def test_read_discharge_cutoff_percent(hass, state, attrs, expected):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, state, attrs)
    assert read_discharge_cutoff_percent(hass) == expected


def test_missing_entity_gives_none(hass):
    assert read_discharge_cutoff_percent(hass) is None


PCT = {"unit_of_measurement": "%"}


def test_sensor_used_when_number_unavailable(hass):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "unavailable", PCT)
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, "17", PCT)
    assert read_discharge_cutoff_percent(hass) == 17.0


@pytest.mark.parametrize(
    ("number", "sensor", "expected"),
    [("12", "17", 17.0), ("20", "13", 20.0), ("15", "15", 15.0)],
)
def test_both_readable_returns_higher(hass, number, sensor, expected):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, number, PCT)
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, sensor, PCT)
    assert read_discharge_cutoff_percent(hass) == expected


@pytest.mark.parametrize(
    ("state", "attrs"),
    [
        ("500", {"unit_of_measurement": "W"}),
        ("150", PCT),
        ("-3", PCT),
        ("unavailable", PCT),
    ],
)
def test_invalid_sensor_ignored(hass, state, attrs):
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, state, attrs)
    assert read_discharge_cutoff_percent(hass) is None
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "12", PCT)
    assert read_discharge_cutoff_percent(hass) == 12.0


def test_input_number_helper_never_read(hass):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "15", PCT)
    hass.states.async_set("input_number.alphaess_discharge_cutoff_soc", "5", PCT)
    hass.states.async_set("input_number.alphaess_discharging_cutoff_soc", "5", PCT)
    assert read_discharge_cutoff_percent(hass) == 15.0
    hass.states.async_remove(NUMBER_DISCHARGE_CUTOFF_SOC)
    assert read_discharge_cutoff_percent(hass) is None


# -- last-known inverter cutoff (persisted) ----------------------------------

from unittest.mock import MagicMock  # noqa: E402

from custom_components.alpha_ems_manager.coordinator import (  # noqa: E402
    AlphaEmsCoordinator,
)
from custom_components.alpha_ems_manager.storage import (  # noqa: E402
    LearningStore,
)


async def test_last_known_cutoff_round_trips_and_saves_on_change_only(hass):
    store = LearningStore(hass, "entry-cutoff")
    store.schedule_save = MagicMock()
    assert store.note_inverter_cutoff(None) is False
    assert store.note_inverter_cutoff(12.0) is True
    assert store.note_inverter_cutoff(12.0) is False
    assert store.note_inverter_cutoff(None) is False
    assert store.last_inverter_cutoff_percent == 12.0
    assert store.schedule_save.call_count == 1
    await store.async_save_now()

    reloaded = LearningStore(hass, "entry-cutoff")
    await reloaded.async_load("UTC")
    assert reloaded.last_inverter_cutoff_percent == 12.0


@pytest.mark.parametrize("bad", [-1, 100.5, "12", True, None, float("nan"), [1]])
async def test_invalid_or_absent_stored_cutoff_loads_as_none(hass, hass_storage, bad):
    hass_storage["alpha_ems_manager.entry-bad.learning"] = {
        "version": 1,
        "minor_version": 1,
        "key": "alpha_ems_manager.entry-bad.learning",
        "data": {"days": {}, "execution": {"last_inverter_cutoff_percent": bad}},
    }
    store = LearningStore(hass, "entry-bad")
    await store.async_load("UTC")
    assert store.last_inverter_cutoff_percent is None


async def test_store_without_the_key_loads_as_none(hass):
    store = LearningStore(hass, "entry-old")
    await store.async_load("UTC")
    assert store.last_inverter_cutoff_percent is None


async def test_known_inverter_cutoff_sources(hass):
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = hass
    coord.store = LearningStore(hass, "entry-known")
    assert coord._known_inverter_cutoff() == (None, "none")
    coord.store.last_inverter_cutoff_percent = 11.0
    assert coord._known_inverter_cutoff() == (11.0, "persisted")
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, "15", {"unit_of_measurement": "%"}
    )
    assert coord._known_inverter_cutoff() == (15.0, "live")


async def test_refresh_remembers_the_live_value_and_keeps_it_when_unreadable(hass):
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = hass
    coord.store = LearningStore(hass, "entry-refresh")
    coord.store.schedule_save = MagicMock()
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, "9", {"unit_of_measurement": "%"}
    )
    coord._refresh_known_inverter_cutoff()
    coord._refresh_known_inverter_cutoff()
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "unavailable")
    coord._refresh_known_inverter_cutoff()
    assert coord.store.last_inverter_cutoff_percent == 9.0
    assert coord.store.schedule_save.call_count == 1
