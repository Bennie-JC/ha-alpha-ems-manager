"""Coordinator samples the inverter energy counters (#5701)."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    SENSOR_BATTERY_TOTAL_CHARGE as CHARGE,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    SENSOR_BATTERY_TOTAL_DISCHARGE as DISCHARGE,
)
from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
    CounterSamples,
)


async def _coord(hass, mock_config_entry):
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={},
        version=mock_config_entry.version,
        entry_id="counter-sample-entry",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_refresh_samples_both_counters_and_persists(
    hass, mock_config_entry
) -> None:  # AC-1, AC-3
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_set(CHARGE, "10.5")
    hass.states.async_set(DISCHARGE, "7.25")
    await coord._async_update_data()
    assert [v for _, v in coord.counter_samples.samples(CHARGE)] == [10.5]
    assert [v for _, v in coord.counter_samples.samples(DISCHARGE)] == [7.25]
    stored = coord.runtime_store.get("battery_counter_samples")
    restored = CounterSamples.from_dict(stored)
    assert restored.samples(CHARGE) == coord.counter_samples.samples(CHARGE)
    assert restored.samples(DISCHARGE) == coord.counter_samples.samples(DISCHARGE)


@pytest.mark.parametrize("bad", ["unavailable", "unknown", "abc", "-4"])
async def test_refresh_skips_unusable_states(hass, mock_config_entry, bad) -> None:
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_set(CHARGE, bad)
    await coord._async_update_data()
    assert coord.counter_samples.samples(CHARGE) == []


async def test_refresh_without_entities_is_quiet(
    hass, mock_config_entry, caplog
) -> None:  # AC-5
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_remove(CHARGE)
    hass.states.async_remove(DISCHARGE)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        coord._sample_battery_counters(coord.last_refresh_at + timedelta(minutes=1))
    assert coord.counter_samples.samples(CHARGE) == []
    assert not [r for r in caplog.records if "counter" in r.getMessage().lower()]
