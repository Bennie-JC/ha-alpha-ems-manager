"""Removal of the entry restores the base boiler setpoint (once, best effort)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.alpha_ems_manager import boiler_write
from custom_components.alpha_ems_manager import ems_runner as runner_mod
from custom_components.alpha_ems_manager.boiler_write import (
    SKIPPED,
    WRITTEN,
    async_send_base_setpoint,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    PENDING_BOILER_RELEASE_KEY,
)

ENTITY = "water_heater.synthetic"
BASE = 45.0
OPTIONS = {"permit_boiler": True, "boiler_device": ENTITY}


def _arm(entry: MockConfigEntry, hass: HomeAssistant, *, written=55.0, options=None):
    coord = entry.runtime_data
    coord.control_mode = CONTROL_MODE_ACTIVE
    coord.ems_shadow._boiler_base_c = BASE
    coord.ems_shadow.boiler_write.last_written_c = written
    hass.states.async_set(
        ENTITY, "eco", {"temperature": 55, "min_temp": 30, "max_temp": 75}
    )
    return patch.object(runner_mod, "ev_options", lambda c: options or OPTIONS)


async def test_unload_then_remove_writes_base_once(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    calls = async_mock_service(hass, "water_heater", "set_temperature")
    with _arm(setup_integration, hass):
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        record = hass.data[PENDING_BOILER_RELEASE_KEY][setup_integration.entry_id]
        assert record == {
            "entity": ENTITY,
            "base_c": BASE,
            "permitted": True,
            "written_c": 55.0,
        }
        assert calls == []  # unload itself never writes
        await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert [c.data for c in calls] == [{"entity_id": ENTITY, "temperature": BASE}]
    assert hass.data[PENDING_BOILER_RELEASE_KEY] == {}


async def test_unload_then_reload_writes_nothing_and_drops_record(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    calls = async_mock_service(hass, "water_heater", "set_temperature")
    with _arm(setup_integration, hass):
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        assert setup_integration.entry_id in hass.data[PENDING_BOILER_RELEASE_KEY]
        assert await hass.config_entries.async_setup(setup_integration.entry_id)
        await hass.async_block_till_done()
    assert hass.data[PENDING_BOILER_RELEASE_KEY] == {}
    await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert calls == []


@pytest.mark.parametrize(
    ("written", "options"),
    [
        (None, None),  # the EMS wrote nothing
        (BASE, None),  # last write is at base
        (55.0, {**OPTIONS, "permit_boiler": False}),  # permission off
    ],
)
async def test_no_record_and_no_write(
    hass: HomeAssistant, setup_integration: MockConfigEntry, written, options
) -> None:
    calls = async_mock_service(hass, "water_heater", "set_temperature")
    with _arm(setup_integration, hass, written=written, options=options):
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        assert hass.data.get(PENDING_BOILER_RELEASE_KEY, {}) == {}
        await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert calls == []


async def test_unavailable_boiler_at_removal_does_not_raise(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    calls = async_mock_service(hass, "water_heater", "set_temperature")
    with _arm(setup_integration, hass):
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        hass.states.async_set(ENTITY, "unavailable")
        await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert calls == []


async def test_failing_service_at_removal_does_not_raise(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    async def boom(call):
        raise RuntimeError("x")

    hass.services.async_register("water_heater", "set_temperature", boom)
    with _arm(setup_integration, hass):
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        await hass.config_entries.async_remove(setup_integration.entry_id)
        await hass.async_block_till_done()
    assert hass.data[PENDING_BOILER_RELEASE_KEY] == {}


async def test_helper_caps_value_at_60_and_skips_missing(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "water_heater", "set_temperature")
    hass.states.async_set(ENTITY, "eco", {"temperature": 50, "min_temp": 30})
    result = await async_send_base_setpoint(hass, ENTITY, 90.0)
    assert result.status == WRITTEN
    assert calls[0].data["temperature"] == boiler_write.BOILER_SETPOINT_MAX_C
    assert (
        await async_send_base_setpoint(hass, "water_heater.none", 45.0)
    ).status == SKIPPED
    assert (await async_send_base_setpoint(hass, None, 45.0)).status == SKIPPED
    assert len(calls) == 1
