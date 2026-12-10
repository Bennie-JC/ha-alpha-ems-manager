"""The ``battery_owner`` enum sensor publishes who controls the battery."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

ENTITY = "sensor.alpha_ems_battery_owner"


async def _refresh(hass: HomeAssistant, coordinator) -> None:
    coordinator.async_update_listeners()
    await hass.async_block_till_done()


async def test_state_follows_the_owner(hass: HomeAssistant, setup_integration) -> None:
    coordinator = setup_integration.runtime_data
    now = hass.loop.time()
    assert hass.states.get(ENTITY).state == "automatic"

    coordinator.battery_owner.start_manual(now, 3600)
    await _refresh(hass, coordinator)
    assert hass.states.get(ENTITY).state == "manual"

    coordinator.battery_owner.release_manual(now)
    await _refresh(hass, coordinator)
    assert hass.states.get(ENTITY).state == "returning"

    coordinator.battery_owner.start_manual(now, 3600)
    coordinator.battery_owner.observe(now, {"solar_edge"})
    coordinator.battery_owner.release_manual(now)
    await _refresh(hass, coordinator)
    assert hass.states.get(ENTITY).state == "external"


async def test_options_are_the_four_owner_states(
    hass: HomeAssistant, setup_integration
) -> None:
    state = hass.states.get(ENTITY)
    assert state.attributes["options"] == [
        "automatic",
        "manual",
        "external",
        "returning",
    ]


async def test_unknown_owner_state_falls_back_to_unknown(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.battery_owner.state = "bogus"
    await _refresh(hass, coordinator)
    assert hass.states.get(ENTITY).state == "unknown"

    del coordinator.battery_owner
    await _refresh(hass, coordinator)
    assert hass.states.get(ENTITY).state == "unknown"


async def test_attributes_list_sources_and_expiry(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    now = hass.loop.time()
    coordinator.battery_owner.observe(now, {"zeta", "alpha"})
    await _refresh(hass, coordinator)
    attributes = hass.states.get(ENTITY).attributes
    assert attributes["sources"] == ["alpha", "zeta"]
    assert "takeover_expires_at" not in attributes

    coordinator.battery_owner.start_manual(hass.loop.time(), 3600)
    await _refresh(hass, coordinator)
    attributes = hass.states.get(ENTITY).attributes
    expires = datetime.fromisoformat(attributes["takeover_expires_at"])
    assert expires.utcoffset().total_seconds() == 0
    assert expires > dt_util.utcnow()
    assert expires.tzinfo is not None and expires.astimezone(UTC) == expires


async def test_the_sensor_updates_without_a_coordinator_refresh(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.battery_owner.observe(hass.loop.time(), {"other"})
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "external"
