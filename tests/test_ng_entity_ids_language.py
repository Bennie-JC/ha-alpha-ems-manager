"""Every sensor gets an English entity id on a Dutch instance.

Home Assistant derives the object id of a new entity from its translated name.
Every sensor now has a translated name (en and nl), so
``AlphaEmsSensor.suggested_object_id`` pins the id to the English description
name. A registry entry is never renamed, so existing installs keep their ids.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN

from .entity_ids import ALL_ENTITY_IDS
from .test_translations import bundle

ENUM_SENSORS = {
    "ng_next_action": ("sensor.alpha_ems_next_action", "Next action"),
    "ng_decision_reason": ("sensor.alpha_ems_decision_reason", "Decision reason"),
    "ng_active_strategy": ("sensor.alpha_ems_active_strategy", "Active strategy"),
    "ng_fallback_reason": ("sensor.alpha_ems_fallback_reason", "Fallback reason"),
    "battery_owner": ("sensor.alpha_ems_battery_owner", "Battery Owner"),
}


@pytest.fixture
async def dutch_instance(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> MockConfigEntry:
    """Set up the integration on an instance whose language is Dutch."""
    hass.config.language = "nl"
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.mark.parametrize("key", sorted(ENUM_SENSORS))
async def test_enum_sensor_ids_stay_english_on_dutch_instance(
    hass: HomeAssistant, dutch_instance: MockConfigEntry, key: str
) -> None:
    """The registry id is English while the display name is Dutch."""
    entity_id, english_name = ENUM_SENSORS[key]
    registry = er.async_get(hass)
    entry = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{dutch_instance.entry_id}_{key}"
    )
    assert entry == entity_id
    nl = await bundle(hass, "nl", "entity")
    assert nl[f"component.{DOMAIN}.entity.sensor.{key}.name"] != english_name
    state = hass.states.get(entity_id)
    assert state is not None
    assert str(state.attributes["friendly_name"]).endswith(
        nl[f"component.{DOMAIN}.entity.sensor.{key}.name"]
    )


async def test_every_sensor_id_on_a_dutch_instance_is_a_known_english_id(
    hass: HomeAssistant, dutch_instance: MockConfigEntry
) -> None:
    """A new Dutch install registers exactly the English ids of the fixture."""
    registry = er.async_get(hass)
    ids = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            registry, dutch_instance.entry_id
        )
        if entry.domain == "sensor"
    }
    assert ids
    # The battery payback sensor exists by default (net investment default, #2818).
    assert ids <= {*ALL_ENTITY_IDS, "sensor.alpha_ems_payback_battery"}


async def test_dutch_state_translation_still_resolves(
    hass: HomeAssistant, dutch_instance: MockConfigEntry
) -> None:
    """Adding the names keeps the translated state values."""
    nl = await bundle(hass, "nl", "entity")
    en = await bundle(hass, "en", "entity")
    path = f"component.{DOMAIN}.entity.sensor.ng_next_action.state.charge"
    assert nl[path]
    assert nl[path] != en[path]
