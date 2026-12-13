"""The EMS-NG enum sensors get English entity ids on a Dutch instance.

Home Assistant derives the object id from the translated entity name when the
entity has a name translation. Four enum sensors keep a ``translation_key`` for
their state translations only, so their translation blocks must carry no
``name``; otherwise a Dutch instance gets Dutch ids for these four sensors.
"""

from __future__ import annotations

import re

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN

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
    """The registry id is English and the registry name is not a Dutch string."""
    entity_id, english_name = ENUM_SENSORS[key]
    registry = er.async_get(hass)
    entry = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{dutch_instance.entry_id}_{key}"
    )
    assert entry == entity_id
    reg_entry = registry.async_get(entity_id)
    assert reg_entry is not None
    nl = await bundle(hass, "nl", "entity")
    for translation_key, value in nl.items():
        if translation_key.endswith(f".entity.sensor.{key}.name"):
            pytest.fail(f"nl.json carries a name for {key}: {value}")
    state = hass.states.get(entity_id)
    assert state is not None
    assert str(state.attributes["friendly_name"]).endswith(english_name)


async def test_dutch_state_translation_still_resolves(
    hass: HomeAssistant, dutch_instance: MockConfigEntry
) -> None:
    """Dropping the name keeps the translated state values."""
    nl = await bundle(hass, "nl", "entity")
    en = await bundle(hass, "en", "entity")
    path = f"component.{DOMAIN}.entity.sensor.ng_next_action.state.charge"
    assert nl[path]
    assert nl[path] != en[path]
    # Only the entity-level name is forbidden. State-attribute name
    # translations (``...ng_plan_net_cost.state_attributes.sign.name``) are fine.
    entity_name = re.compile(rf"^component\.{DOMAIN}\.entity\.sensor\.ng_[^.]+\.name$")
    assert not any(entity_name.match(key) for key in nl | en)
