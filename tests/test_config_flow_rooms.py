"""Options flow for climate rooms: add, edit and remove (synthetic ids only)."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import CONF_ROOMS

AIRCO = "climate.test_room_airco"
SENSOR = "sensor.test_room_temperature"
METER = "sensor.test_room_energy"
PRESENCE = "binary_sensor.test_room_presence"
INTERNAL = "sensor.test_room_internal"


async def _open(hass: HomeAssistant, entry: MockConfigEntry, sub: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    for step in ("advanced_menu", "rooms", sub):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
    return result


def _serialise(result: dict) -> dict[str, Any]:
    """Serialise like the frontend and return the defaults it would submit."""
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    submitted: dict[str, Any] = {}
    for field in fields:
        suggested = (field.get("description") or {}).get("suggested_value")
        if "default" in field:
            submitted[field["name"]] = field["default"]
        elif suggested is not None:
            submitted[field["name"]] = suggested
    return submitted


def _room(**extra: Any) -> dict[str, Any]:
    return {"id": "lounge", "name": "Lounge", "airco_entity": AIRCO, **extra}


def _set_rooms(
    hass: HomeAssistant, entry: MockConfigEntry, rooms: list[Any], **more: Any
) -> None:
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_ROOMS: rooms, **more}
    )


FULL = {
    "name": "Study",
    "airco_entity": AIRCO,
    "temperature_sensor": SENSOR,
    "internal_sensor": INTERNAL,
    "presence_sensor": PRESENCE,
    "energy_meter": METER,
    "comfort_temperature_c": 22.5,
    "away_temperature_c": 16.0,
    "day_profile": "day",
    "night_profile": "night",
    "mode": "heat",
    "stage": "active",
}


async def test_the_rooms_menu_lists_add_edit_remove(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    assert "rooms" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "rooms"}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == [
        "room_add",
        "room_edit",
        "room_remove",
        "room_settings",
    ]


async def test_add_room_stores_every_field_and_keeps_other_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1: the room lands in ``rooms`` with all fields."""
    _set_rooms(hass, setup_integration, [], airco_devices=["climate.test_old"])
    result = await _open(hass, setup_integration, "room_add")
    _serialise(result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], FULL)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    rooms = setup_integration.options[CONF_ROOMS]
    assert rooms == [{"id": "study", **FULL}]
    assert setup_integration.options["airco_devices"] == ["climate.test_old"]


async def test_new_room_defaults_to_shadow(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-4: the stage default is shadow, with the room defaults."""
    result = await _open(hass, setup_integration, "room_add")
    defaults = _serialise(result)
    assert defaults["stage"] == "shadow"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "name": "Den", "airco_entity": AIRCO}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (room,) = setup_integration.options[CONF_ROOMS]
    assert room["stage"] == "shadow"
    assert room["id"] == "den"


async def test_adding_a_room_with_a_taken_name_gets_a_unique_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _set_rooms(hass, setup_integration, [_room()])
    result = await _open(hass, setup_integration, "room_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Lounge", "airco_entity": "climate.test_other"}
    )
    ids = [r["id"] for r in setup_integration.options[CONF_ROOMS]]
    assert ids == ["lounge", "lounge_2"]


async def test_add_room_needs_a_name(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _open(hass, setup_integration, "room_add")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "  ", "airco_entity": AIRCO}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "room_name_required"}
    assert not setup_integration.options.get(CONF_ROOMS)


async def test_edit_changes_one_room_and_leaves_the_rest_identical(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2."""
    other = {"id": "den", "name": "Den", "airco_entity": "climate.test_den", "x": 1}
    _set_rooms(hass, setup_integration, [_room(), other])
    result = await _open(hass, setup_integration, "room_edit")
    _serialise(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room": "lounge"}
    )
    assert result["step_id"] == "room_edit_details"
    defaults = _serialise(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**defaults, "name": "Lounge 2", "comfort_temperature_c": 23.0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    first, second = setup_integration.options[CONF_ROOMS]
    assert first["name"] == "Lounge 2"
    assert first["id"] == "lounge"
    assert first["comfort_temperature_c"] == 23.0
    assert second == other


@pytest.mark.parametrize("stored", [None, "", "sensor.test_gone"])
async def test_clear_flags_drop_optional_links_and_stale_values_serialise(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: Any
) -> None:
    """AC-5 and AC-6: a stored None, blank or stale entity still renders."""
    room = _room(
        temperature_sensor=SENSOR,
        internal_sensor=stored,
        presence_sensor=PRESENCE,
        energy_meter=METER,
        day_profile=stored,
    )
    _set_rooms(hass, setup_integration, [room])
    result = await _open(hass, setup_integration, "room_edit")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room": "lounge"}
    )
    defaults = _serialise(result)
    # Submitting the defaults alone keeps the links.
    again = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(defaults)
    )
    assert again["type"] is FlowResultType.CREATE_ENTRY
    kept = setup_integration.options[CONF_ROOMS][0]
    assert kept["temperature_sensor"] == SENSOR
    assert kept["energy_meter"] == METER

    result = await _open(hass, setup_integration, "room_edit")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room": "lounge"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **defaults,
            "clear_temperature_sensor": True,
            "clear_presence_sensor": True,
            "clear_energy_meter": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    cleared = setup_integration.options[CONF_ROOMS][0]
    for key in ("temperature_sensor", "presence_sensor", "energy_meter"):
        assert key not in cleared
    assert cleared["airco_entity"] == AIRCO


async def test_remove_the_last_room_leaves_an_empty_list_and_old_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-3 (and AC-6 for the pick forms)."""
    _set_rooms(hass, setup_integration, [_room()], airco_devices=["climate.test_old"])
    result = await _open(hass, setup_integration, "room_remove")
    _serialise(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room": "lounge"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_ROOMS] == []
    assert setup_integration.options["airco_devices"] == ["climate.test_old"]


async def test_remove_keeps_the_other_rooms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    other = {"id": "den", "name": "Den", "airco_entity": "climate.test_den"}
    _set_rooms(hass, setup_integration, [_room(), other])
    result = await _open(hass, setup_integration, "room_remove")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room": "lounge"}
    )
    assert setup_integration.options[CONF_ROOMS] == [other]


@pytest.mark.parametrize("sub", ["room_edit", "room_remove"])
async def test_edit_and_remove_without_rooms_return_to_the_menu(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sub: str
) -> None:
    result = await _open(hass, setup_integration, sub)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "rooms"


@pytest.mark.parametrize("stored", [None, "", "abc", True, 0, 99999, 45])
async def test_room_settings_serialise_and_submit_the_default_duration(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: Any
) -> None:
    """AC-6/AC-7: the duration field renders like the frontend, stored None too."""
    _set_rooms(hass, setup_integration, [_room()], room_override_minutes=stored)
    result = await _open(hass, setup_integration, "room_settings")
    assert result["type"] is FlowResultType.FORM
    defaults = _serialise(result)
    expected = 45.0 if stored == 45 else 120.0
    assert defaults == {"room_override_minutes": expected}
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(defaults)
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["room_override_minutes"] == expected
    assert setup_integration.options[CONF_ROOMS] == [_room()]


async def test_room_settings_save_a_new_duration(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-6: a changed duration is stored and the rooms stay untouched."""
    _set_rooms(hass, setup_integration, [_room()])
    result = await _open(hass, setup_integration, "room_settings")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room_override_minutes": 30}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["room_override_minutes"] == 30
    assert setup_integration.options[CONF_ROOMS] == [_room()]
