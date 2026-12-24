"""Clean-install proof for an upgrade: a migrated beta.59 entry loads.

An invented beta.59 entry (version 2, minor 2, linked to an FQP entry that is not
installed) is migrated by Home Assistant and set up. Everything here is invented.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    SELECT_CONTROL_MODE,
    SENSOR_CONTROL_STATE,
)
from custom_components.alpha_ems_manager.ems.discovery.classify import run_classifiers
from custom_components.alpha_ems_manager.option_suggestions import (
    detected_source_entities,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS
from tests.fixtures.beta59.entry import DATA_WITH_FRANK, ENTRY_ID, FRANK_ENTRY_ID

from ..conftest import (
    BATTERY_POWER,
    BATTERY_SOC,
    DAILY_HOUSE_LOAD,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
)

#: Entity ids the beta.59 installation already has, keyed by (platform, key).
KNOWN_IDS = {
    ("select", SELECT_CONTROL_MODE): "select.test_ems_control_mode",
    ("sensor", SENSOR_CONTROL_STATE): "sensor.test_ems_control_state",
}


def _beta59_entry() -> MockConfigEntry:
    data = {
        **DATA_WITH_FRANK,
        "house_load_entity": HOUSE_LOAD,
        "daily_house_load_entity": DAILY_HOUSE_LOAD,
        "battery_soc_entity": BATTERY_SOC,
        "battery_power_entity": BATTERY_POWER,
        "battery_power_sign": "positive_charges",
        "battery_capacity_kwh": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "has_pv": True,
        "pv_power_entity": PV_POWER,
        "grid_power_entity": GRID_POWER,
        "grid_power_sign": "positive_imports",
        "use_pv_forecast": False,
    }
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        entry_id=ENTRY_ID,
        data=data,
        options={"control_horizon_minutes": 45},
        version=CONFIG_ENTRY_VERSION,
        minor_version=2,
    )


async def test_migrated_beta59_entry_loads_without_errors(
    hass: HomeAssistant,
    source_entities,
    caplog,
) -> None:
    entry = _beta59_entry()
    entry.add_to_hass(hass)
    assert not hass.config_entries.async_entries("frank_energie")
    registry = er.async_get(hass)
    for (platform, key), entity_id in KNOWN_IDS.items():
        registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{ENTRY_ID}_{key}",
            config_entry=entry,
            suggested_object_id=entity_id.split(".", 1)[1],
        )
    before = {e.unique_id: e.entity_id for e in registry.entities.values()}
    assert set(before.values()) == set(KNOWN_IDS.values())

    with caplog.at_level(logging.DEBUG):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert entry.data["frank_entry_id"] == FRANK_ENTRY_ID
    after = {e.unique_id: e.entity_id for e in registry.entities.values()}
    for unique_id, entity_id in before.items():
        assert after[unique_id] == entity_id
    # No FQP entry is installed, so setup drops the notice the migration raised.
    assert ir.async_get(hass).async_get_issue(DOMAIN, "fqp_no_longer_needed") is None
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]


@pytest.mark.parametrize(
    "emergency",
    [
        {},
        {"emergency_reserve_enabled": True},
        {"emergency_reserve_enabled": True, "emergency_reserve_override_percent": 60},
    ],
    ids=["reserve-off", "reserve-on", "reserve-on-raised"],
)
async def test_migrated_entry_gets_control_mode_off_and_nothing_else_moves(
    hass: HomeAssistant,
    source_entities,
    emergency: dict,
) -> None:
    """A beta.59 entry has no mode: it starts ``off``, outage control stays off."""
    entry = _beta59_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **emergency}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.options["control_mode"] == "off"
    assert not entry.options.get("outage_automatic_control", False)
    for key, value in emergency.items():
        assert entry.options[key] == value
    assert entry.options["_retired_options"]["control_horizon_minutes"] == 45
    assert "control_horizon_minutes" not in entry.options


async def test_migration_alone_raises_the_fqp_notice(hass: HomeAssistant) -> None:
    entry = _beta59_entry()
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "fqp_no_longer_needed")


READER = "custom_components.alpha_ems_manager.ems.discovery.reader.read_snapshot"
FIXTURES = ("alphaess_standard", "alphaess_extended")
OWN_PV = "sensor.test_own_pv_power"


@pytest.mark.parametrize("name", FIXTURES)
async def test_upgrade_over_a_fixture_keeps_options_and_fills_sources(
    hass: HomeAssistant, name: str, caplog
) -> None:
    """A minor 7 entry keeps what it stores and gains only the missing sources."""
    snapshot = ALL_SCENARIOS[name]().snapshot
    for st in snapshot.states:
        hass.states.async_set(st.entity_id, st.state, dict(st.attributes))
    hass.states.async_set(
        OWN_PV, "2500", {"unit_of_measurement": "W", "device_class": "power"}
    )
    detected = detected_source_entities(run_classifiers(snapshot))
    assert detected["pv_power_entity"] != OWN_PV

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        entry_id=ENTRY_ID,
        data={
            "battery_capacity_kwh": 10.0,
            "battery_max_charge_kw": 5.0,
            "battery_max_discharge_kw": 5.0,
            "battery_power_sign": "positive_charges",
            "grid_power_sign": "positive_imports",
            "has_pv": True,
            "use_pv_forecast": False,
        },
        options={"control_horizon_minutes": 45, "pv_power_entity": OWN_PV},
        version=CONFIG_ENTRY_VERSION,
        minor_version=7,
    )
    entry.add_to_hass(hass)
    with patch(READER, return_value=snapshot), caplog.at_level(logging.DEBUG):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert entry.options["_retired_options"]["control_horizon_minutes"] == 45
    assert "control_horizon_minutes" not in entry.options
    assert entry.options["pv_power_entity"] == OWN_PV
    for key, entity_id in detected.items():
        if key != "pv_power_entity":
            assert entry.options[key] == entity_id
    assert entry.options["migration_backup"]["filled"] == {
        k: v for k, v in detected.items() if k != "pv_power_entity"
    }
    assert not any("confirm" in key for key in entry.options)
    assert "user_terms" not in entry.options and "user_terms" not in entry.data
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]


FLAGS = (
    ("control_execution_enabled", "permit_battery"),
    ("ev_control_enabled", "permit_ev"),
    ("boiler_control_enabled", "permit_boiler"),
    ("airco_control_enabled", "permit_airco"),
)


@pytest.mark.parametrize("combo", range(16))
async def test_old_flags_map_once_to_permits(hass: HomeAssistant, combo: int) -> None:
    """Every on/off combination of the four old flags maps to its permit."""
    flags = {key: bool(combo >> i & 1) for i, (key, _) in enumerate(FLAGS)}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        entry_id=ENTRY_ID,
        data={"name": "Home"},
        options={**flags, "outage_automatic_control": True},
        version=CONFIG_ENTRY_VERSION,
        minor_version=8,
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    for key, permit in FLAGS:
        assert entry.options[permit] is flags[key]
        assert entry.options[key] is flags[key]
    assert entry.options["permit_pv_curtail"] is False
    assert entry.options["outage_automatic_control"] is True


def test_map_airco_devices_gives_a_one_entry_list_and_keeps_the_old_key() -> None:
    from custom_components.alpha_ems_manager.migration import map_airco_devices

    out = map_airco_devices({"airco_device": " climate.living "})
    assert out["airco_devices"] == ["climate.living"]
    assert out["airco_device"] == " climate.living "
    assert map_airco_devices(out) == out
    kept = {"airco_device": "climate.a", "airco_devices": ["climate.b", "climate.c"]}
    assert map_airco_devices(kept) == kept
    assert "airco_devices" not in map_airco_devices({"airco_device": "  "})
    assert "airco_devices" not in map_airco_devices({})
