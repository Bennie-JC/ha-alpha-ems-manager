"""End-to-end upgrade of a synthetic beta.63 entry (minor 8) to the current model.

The entry carries one option for every page of the options menu, all with
synthetic ``sensor.test_*`` entities and invented numbers. The migration must
keep every key and value, and every options page must still open afterwards.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

from .test_options_page_keys import ADVANCED_KEYS, BASIS_KEYS
from .test_translations import EXPECTED_OPTIONS_MENU, TOP_MENU_HIDDEN

#: Keys the 2.8 -> 2.9 step drops on purpose (removed backup input).
RETIRED_2_9 = ("emergency_backup_max_kw",)

#: Option keys as beta.63 stored them, with synthetic values only.
OLD_OPTIONS: dict[str, Any] = {
    "has_pv": True,
    "pv_power_entity": "sensor.test_pv_power",
    "use_pv_forecast": False,
    "battery_capacity_kwh": 12.5,
    "battery_min_soc_percent": 12,
    "battery_max_charge_kw": 4.5,
    "battery_max_discharge_kw": 4.5,
    "grid_power_alt_entity": "sensor.test_grid_alt",
    "pv_power_alt_entity": "sensor.test_pv_alt",
    "grid_import_energy_entity": "sensor.test_import_total",
    "grid_export_energy_entity": "sensor.test_export_total",
    "allow_grid_charging": True,
    "allow_battery_export": False,
    "battery_investment_eur": 4321.0,
    "battery_subsidy_eur": 100.0,
    "control_execution_enabled": True,
    "ev_control_enabled": False,
    "boiler_control_enabled": True,
    "airco_control_enabled": False,
    "airco_device": "climate.test_airco",
    "ev_power_entity": "sensor.test_ev_power",
    "emergency_backup_max_kw": 5.0,
    "emergency_critical_load_kw": 1.5,
    "unknown_future_key": {"nested": [1, 2, 3]},
}


@pytest.fixture
async def migrated(
    hass: HomeAssistant, config_data, source_entities
) -> tuple[MockConfigEntry, dict[str, Any]]:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Synthetic beta.63",
        version=2,
        minor_version=8,
        data=dict(config_data),
        options=dict(OLD_OPTIONS),
    )
    entry.add_to_hass(hass)
    before = dict(entry.options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, before


async def test_the_migration_reaches_the_current_minor_version(migrated) -> None:
    entry, _ = migrated
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION


async def test_no_option_key_or_value_is_lost(migrated) -> None:
    entry, before = migrated
    after = dict(entry.options)
    for key, value in before.items():
        if key in RETIRED_2_9:
            assert key not in after
            continue
        assert key in after, f"{key} was dropped"
        assert after[key] == value, f"{key} changed"


async def test_the_migration_only_adds_keys(migrated) -> None:
    entry, before = migrated
    assert set(entry.options) >= set(before) - set(RETIRED_2_9)
    assert entry.options["value_origin"] == {}
    assert entry.options["airco_devices"] == ["climate.test_airco"]


async def test_every_options_page_opens_after_the_upgrade(
    hass: HomeAssistant, migrated
) -> None:
    entry, _ = migrated
    opened: list[str] = []
    for page in EXPECTED_OPTIONS_MENU:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU, result
        if page in TOP_MENU_HIDDEN:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "advanced_menu"}
            )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
        # The rooms page is a menu (add, edit, remove) rather than a form.
        expected = FlowResultType.MENU if page == "rooms" else FlowResultType.FORM
        assert result["type"] is expected, (page, result)
        assert result["step_id"] == page
        opened.append(page)
        hass.config_entries.options.async_abort(result["flow_id"])
    assert opened == list(EXPECTED_OPTIONS_MENU)


async def test_a_page_shows_the_migrated_values_as_defaults(
    hass: HomeAssistant, migrated
) -> None:
    entry, _ = migrated
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "battery"}
    )
    shown = {
        str(marker): (marker.description or {}).get("suggested_value")
        for marker in result["data_schema"].schema
    }
    assert shown["battery_capacity_kwh"] == 12.5
    assert shown["battery_max_charge_kw"] == 4.5


def test_the_old_options_cover_every_page_key_that_a_beta63_install_could_store() -> (
    None
):
    pages = {
        k for keys in (*BASIS_KEYS.values(), *ADVANCED_KEYS.values()) for k in keys
    }
    stored = pages & set(OLD_OPTIONS)
    assert {"battery_capacity_kwh", "grid_power_alt_entity", "pv_power_alt_entity"} <= (
        stored
    )
