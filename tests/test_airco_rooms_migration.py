"""Idempotent airco_devices -> rooms migration with device-id resolution."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_DEVICES,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_ROOMS,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    ROOM_STAGE_SHADOW,
)
from custom_components.alpha_ems_manager.migration import (
    map_airco_devices,
    map_rooms,
    pick_climate_entity,
)

SENSORS = {
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.indoor",
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.outdoor",
}
MODULE = "custom_components.alpha_ems_manager.migration"


def test_one_shadow_room_per_unit_with_house_wide_sensors() -> None:
    opts = {**SENSORS, CONF_AIRCO_DEVICES: ["climate.a", "climate.b"]}
    rooms = map_rooms(opts)[CONF_ROOMS]
    assert [r["airco_entity"] for r in rooms] == ["climate.a", "climate.b"]
    assert {r["stage"] for r in rooms} == {ROOM_STAGE_SHADOW}
    assert len({r["id"] for r in rooms}) == 2
    for room in rooms:
        assert room["temperature_sensor"] == "sensor.indoor"
        assert room["outdoor_sensor"] == "sensor.outdoor"


def test_idempotent_and_existing_rooms_untouched() -> None:
    opts = {**SENSORS, CONF_AIRCO_DEVICES: ["climate.a"]}
    once = map_rooms(opts)
    assert map_rooms(once) == once
    mine = [{"id": "x", "airco_entity": "climate.z", "stage": "active"}]
    assert map_rooms({**opts, CONF_ROOMS: mine})[CONF_ROOMS] == mine


def test_old_keys_remain() -> None:
    opts = {**SENSORS, CONF_AIRCO_DEVICE: "climate.a"}
    opts = map_airco_devices(opts)
    out = map_rooms(opts)
    assert out[CONF_AIRCO_DEVICE] == "climate.a"
    assert out[CONF_AIRCO_DEVICES] == ["climate.a"]
    for key, value in SENSORS.items():
        assert out[key] == value
    assert len(out[CONF_ROOMS]) == 1


def test_device_id_is_resolved_and_unresolvable_is_kept(caplog) -> None:
    seen = []

    def resolve(value):
        seen.append(value)
        return {"dev1": "climate.living"}.get(value)

    opts = {CONF_AIRCO_DEVICES: ["dev1", "dev2", "climate.k"]}
    with caplog.at_level(logging.WARNING, logger=MODULE):
        rooms = map_rooms(opts, resolve)[CONF_ROOMS]
    assert [r["airco_entity"] for r in rooms] == ["climate.living", "dev2", "climate.k"]
    assert seen == ["dev1", "dev2"]  # a climate.* value is never resolved
    assert sum("dev2" in m for m in caplog.messages) == 1


def test_unresolvable_without_resolver_or_when_resolver_raises() -> None:
    def boom(_):
        raise RuntimeError("registry")

    opts = {CONF_AIRCO_DEVICES: ["dev1"]}
    assert map_rooms(opts)[CONF_ROOMS][0]["airco_entity"] == "dev1"
    assert map_rooms(opts, boom)[CONF_ROOMS][0]["airco_entity"] == "dev1"


def test_several_climate_entities_pick_first_enabled_and_warn_once(caplog) -> None:
    entries = [
        ("climate.b", False),
        ("climate.a", True),
        ("sensor.x", False),
        ("climate.c", False),
    ]
    with caplog.at_level(logging.WARNING, logger=MODULE):
        assert pick_climate_entity("dev1", entries) == "climate.b"
    assert len([m for m in caplog.messages if "2 climate" in m]) == 1
    assert pick_climate_entity("dev1", [("climate.a", True)]) is None
    assert pick_climate_entity("dev1", [("sensor.x", False)]) is None


def test_no_airco_configuration_adds_no_rooms_key() -> None:
    assert CONF_ROOMS not in map_rooms({**SENSORS, "other": 1})
    assert CONF_ROOMS not in map_rooms({CONF_AIRCO_DEVICE: "  "})


async def test_setup_path_resolves_device_id_through_registry(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=8, data={}, options={}
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("t", "ac")}
    )
    reg = er.async_get(hass)
    for uid, ent, disabled in (
        ("1", "climate.zz_unit", None),
        ("2", "climate.aa_off", er.RegistryEntryDisabler.USER),
        ("3", "climate.mm_unit", None),
    ):
        reg.async_get_or_create(
            "climate",
            "t",
            uid,
            suggested_object_id=ent.split(".")[1],
            device_id=device.id,
            config_entry=entry,
            disabled_by=disabled,
        )
    hass.config_entries.async_update_entry(
        entry, options={**SENSORS, CONF_AIRCO_DEVICE: device.id}
    )
    assert await async_migrate_entry(hass, entry) is True
    rooms = entry.options[CONF_ROOMS]
    assert [r["airco_entity"] for r in rooms] == ["climate.mm_unit"]
    assert rooms[0]["stage"] == ROOM_STAGE_SHADOW
    assert entry.options[CONF_AIRCO_DEVICE] == device.id
    assert entry.options[CONF_AIRCO_DEVICES] == [device.id]


async def _run_2_14(hass: HomeAssistant, options: dict) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=14, data={}, options=options
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    return entry


async def test_2_14_step_maps_airco_devices_to_shadow_rooms(
    hass: HomeAssistant,
) -> None:
    entry = await _run_2_14(
        hass, {**SENSORS, CONF_AIRCO_DEVICES: ["climate.a", "climate.b"]}
    )
    rooms = entry.options[CONF_ROOMS]
    assert [r["airco_entity"] for r in rooms] == ["climate.a", "climate.b"]
    assert {r["stage"] for r in rooms} == {ROOM_STAGE_SHADOW}
    assert entry.options[CONF_AIRCO_DEVICES] == ["climate.a", "climate.b"]


async def test_2_14_step_keeps_existing_rooms_byte_identical(
    hass: HomeAssistant,
) -> None:
    mine = [{"id": "x", "airco_entity": "climate.z", "stage": "active"}]
    entry = await _run_2_14(hass, {CONF_AIRCO_DEVICES: ["climate.a"], CONF_ROOMS: mine})
    assert entry.options[CONF_ROOMS] == mine


async def test_2_14_step_without_airco_devices_adds_no_rooms(
    hass: HomeAssistant,
) -> None:
    entry = await _run_2_14(hass, {**SENSORS})
    assert CONF_ROOMS not in entry.options


async def test_2_14_step_is_idempotent_and_calls_no_service(
    hass: HomeAssistant,
) -> None:
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import _migrate_2_14_to_2_15

    with patch("homeassistant.core.ServiceRegistry.async_call") as call:
        entry = await _run_2_14(hass, {CONF_AIRCO_DEVICES: ["climate.a"]})
        first = dict(entry.options)
        _migrate_2_14_to_2_15(hass, entry)
        assert dict(entry.options) == first
    call.assert_not_called()
