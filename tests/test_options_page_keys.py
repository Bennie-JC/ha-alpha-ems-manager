"""Basis versus advanced option keys of the battery, grid and solar pages.

The two constants are the table of this change: per page, the keys a consumer
sees on the page (basis) and the technical keys that live on the Advanced page.
Each key is on exactly one page; stored option keys never change.
"""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

pytestmark = pytest.mark.usefixtures("full_profile")

BASIS_KEYS: dict[str, tuple[str, ...]] = {
    "battery": (
        "battery_soc_entity",
        "battery_power_entity",
        "battery_power_sign",
        "battery_capacity_kwh",
        "battery_min_soc_percent",
        "battery_max_charge_kw",
        "inverter_ac_max_kw",
        "inverter_model",
        "battery_max_discharge_kw",
    ),
    "grid": (
        "house_load_entity",
        "grid_power_entity",
        "grid_power_sign",
        "frank_entry_id",
    ),
    "solar": (
        "has_pv",
        "pv_power_entity",
        "use_pv_forecast",
        "solcast_entry_id",
        "selected_solcast_site_ids",
    ),
    # One page per device: planning inputs and the vehicle, no write targets.
    "ev": (
        "ev_power_entity",
        "ev_planning_enabled",
        "ev_departure_time",
        "ev_required_energy_kwh",
        "ev_power_min_w",
        "ev_power_max_w",
        "ev_max_current_a",
        "ev_soc_entity",
        "ev_state_entity",
        "ev_soc_age_entity",
        "ev_plug_entity",
        "ev_energy_added_entity",
        "ev_battery_kwh",
        "ev_min_soc",
        "ev_target_soc",
        "ev_charge_efficiency",
        "ev_phases",
        "ev_departure_mon",
        "ev_departure_tue",
        "ev_departure_wed",
        "ev_departure_thu",
        "ev_departure_fri",
        "ev_departure_sat",
        "ev_departure_sun",
        "ev_window_start",
        "ev_window_end",
        "ev_charge_stop_enabled",
        "ev_charge_stop_time",
        "ev_soc_max_age_min",
        "ev_control_stage",
        "ev_shadow_joint_enabled",
        "ev_hold_when_idle_enabled",
        "ev_write_without_readback",
        "ev_require_exit_checks",
        "ev_manual_kwh",
        "ev_manual_km",
        "ev_kwh_per_100km",
        "ev_grid_import_limit_kw",
        # #3973 (charge limit, target override) and #3917 (unknown-SoC fallback).
        "ev_charge_limit_entity",
        "ev_target_soc_override",
        "ev_unknown_soc_min_target",
        "ev_unknown_soc_wait_min",
    ),
    "boiler": (
        "boiler_planning_enabled",
        "boiler_power_max_kw",
        "boiler_volume_l",
        "boiler_temperature_entity",
        "boiler_energy_entity",
        "boiler_power_entity",
        "boiler_t_min_c",
        "boiler_t_max_c",
        "boiler_comfort_c",
    ),
    "airco": (
        "airco_planning_enabled",
        "airco_outdoor_temperature_entity",
        "airco_indoor_temperature_entity",
        "airco_power_max_kw",
        "airco_heat_below_c",
        "airco_cool_above_c",
        "weather_load_enabled",
        "weather_load_add_back_flex",
        "weather_entity",
        "weather_fallback_entity",
    ),
    "preferences": ("savings_vs_comfort",),
}

#: Keys no basis page may show: the per-device control switches and every write
#: target of the devices. They stay stored; write targets are edited on the
#: advanced control targets page.
FORBIDDEN_BASIS_KEYS: frozenset[str] = frozenset(
    {
        "ev_control_enabled",
        "boiler_control_enabled",
        "airco_control_enabled",
        "ev_charger_entity",
        "ev_limit_readback_entity",
        "ev_charger_device",
        "ev_charge_switch_entity",
        "ev_current_number_entity",
        "ev_power_number_entity",
        "ev_mode_select_entity",
        "boiler_device",
        "airco_device",
    }
)

#: Technical keys that belong to the Advanced page, with the page they came from.
ADVANCED_KEYS: dict[str, tuple[str, ...]] = {
    "battery": (),
    "grid": (
        "daily_house_load_entity",
        "grid_import_energy_entity",
        "grid_export_energy_entity",
        "inverter_grid_import_energy_entity",
        "inverter_grid_export_energy_entity",
        "battery_charge_energy_entity",
        "battery_discharge_energy_entity",
        "grid_power_alt_entity",
        "grid_source_override",
    ),
    "solar": (
        "pv_power_alt_entity",
        "pv_source_override",
    ),
    # Write targets: the devices the EMS commands (control targets page).
    "control_targets": (
        "ev_charger_entity",
        "ev_limit_readback_entity",
        "ev_charger_device",
        "ev_charge_switch_entity",
        "ev_current_number_entity",
        "ev_power_number_entity",
        "ev_mode_select_entity",
        "boiler_device",
        "airco_device",
    ),
}

# Conditionally rendered: needs a Solcast entry (and readable sites).
_CONDITIONAL = {"selected_solcast_site_ids"}
_ADVANCED_MOVED = {
    "daily_house_load_entity",
    "grid_import_energy_entity",
    "grid_export_energy_entity",
    "inverter_grid_import_energy_entity",
    "inverter_grid_export_energy_entity",
    "battery_charge_energy_entity",
    "battery_discharge_energy_entity",
}


def _all(table: dict[str, tuple[str, ...]]) -> list[str]:
    return [key for keys in table.values() for key in keys]


def test_every_key_is_in_exactly_one_list() -> None:
    keys = _all(BASIS_KEYS) + _all(ADVANCED_KEYS)
    assert len(keys) == len(set(keys))


ADVANCED_PAGES = (
    "control",
    "energy",
    "advanced",
    "supplier_advanced",
    "control_targets",
)


async def _page_keys(hass: HomeAssistant, entry_id: str, page: str) -> list[str]:
    result = await hass.config_entries.options.async_init(entry_id)
    if page in ADVANCED_PAGES:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": page}
    )
    assert result["type"] is FlowResultType.FORM
    # The clear_* checkboxes belong to the field they clear, not to a page key.
    return [
        str(marker)
        for marker in result["data_schema"].schema
        if not str(marker).startswith("clear_")
    ]


async def test_basis_pages_render_only_their_basis_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    seen: list[str] = []
    for page, expected in BASIS_KEYS.items():
        keys = await _page_keys(hass, setup_integration.entry_id, page)
        assert set(keys) <= set(expected), page
        assert set(expected) - set(keys) <= _CONDITIONAL, page
        seen += keys
    assert len(seen) == len(set(seen)), "a key appears on two basis pages"


async def test_the_advanced_page_renders_the_moved_and_alt_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    keys: list[str] = []
    for page in ADVANCED_PAGES:
        keys += await _page_keys(hass, setup_integration.entry_id, page)
    assert set(_all(ADVANCED_KEYS)) <= set(keys)
    assert not set(keys) & set(_all(BASIS_KEYS))


async def test_every_advanced_key_is_on_exactly_one_advanced_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    counts: dict[str, int] = {}
    for page in ADVANCED_PAGES:
        for key in await _page_keys(hass, setup_integration.entry_id, page):
            counts[key] = counts.get(key, 0) + 1
    for key in _all(ADVANCED_KEYS):
        assert counts.get(key) == 1, (key, counts.get(key))


async def test_control_targets_save_under_the_old_keys_and_leave_others(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control_targets"}
    )
    assert result["step_id"] == "control_targets"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"airco_device": "dev_airco", "boiler_device": "dev_boiler"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["airco_device"] == "dev_airco"
    assert setup_integration.options["boiler_device"] == "dev_boiler"
    for key, value in before.items():
        if key == "value_origin":
            # Saving records the origin of the two edited keys; others stay.
            origin = setup_integration.options[key]
            assert origin == {**value, "airco_device": "user", "boiler_device": "user"}
            continue
        assert setup_integration.options[key] == value


async def test_moved_keys_keep_their_value_when_a_basis_page_is_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    stored: dict[str, Any] = {
        "daily_house_load_entity": "sensor.daily",
        "grid_import_energy_entity": "sensor.import",
        "grid_export_energy_entity": "sensor.export",
        "grid_power_alt_entity": "sensor.alt",
        "grid_source_override": "manual",
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    for page in ("grid", "solar", "battery"):
        result = await hass.config_entries.options.async_init(
            setup_integration.entry_id
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
        current = {**setup_integration.data, **setup_integration.options}
        payload = {
            str(m): current[str(m)]
            for m in result["data_schema"].schema
            if current.get(str(m)) is not None
        }
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY, (page, result)
        for key, value in stored.items():
            assert setup_integration.options[key] == value, (page, key)


def test_advanced_page_texts_are_at_most_200_characters() -> None:
    import json
    from pathlib import Path

    base = Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    for language in ("en", "nl"):
        steps = json.loads((base / "translations" / f"{language}.json").read_text())[
            "options"
        ]["step"]
        for page in (*ADVANCED_PAGES, "advanced_menu"):
            texts = {"title": steps[page]["title"]}
            texts["description"] = steps[page].get("description", "")
            for group in ("data", "data_description", "menu_options"):
                texts |= {
                    f"{group}.{k}": v for k, v in steps[page].get(group, {}).items()
                }
            for name, text in texts.items():
                assert len(text) <= 200, (language, page, name, len(text))


async def test_control_targets_are_prefilled_from_discovery(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from unittest.mock import patch

    suggested = {"airco_device": "dev_discovered"}
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "boiler_device": "dev_stored"},
    )
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    with patch(
        "custom_components.alpha_ems_manager.config_flow.AlphaEmsOptionsFlow."
        "_control_target_suggestions",
        return_value=suggested,
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "control_targets"}
        )
    values = {
        str(m): m.description["suggested_value"]
        for m in result["data_schema"].schema
        if m.description and "suggested_value" in m.description
    }
    assert values["airco_device"] == "dev_discovered"
    assert values["boiler_device"] == "dev_stored"


async def test_no_forbidden_key_is_on_any_basis_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for page in BASIS_KEYS:
        keys = await _page_keys(hass, setup_integration.entry_id, page)
        assert not set(keys) & FORBIDDEN_BASIS_KEYS, page


def test_the_forbidden_keys_are_the_write_site_keys() -> None:
    assert set(ADVANCED_KEYS["control_targets"]) <= FORBIDDEN_BASIS_KEYS
    assert not FORBIDDEN_BASIS_KEYS & set(_all(BASIS_KEYS))


async def test_each_device_has_exactly_one_basis_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    for device in ("ev", "boiler", "airco"):
        assert device in result["menu_options"]
    for old in ("ev_vehicle", "heating"):
        assert old not in result["menu_options"]
    prefixed = {
        device: {k for k in _all(BASIS_KEYS) if k.startswith(f"{device}_")}
        for device in ("ev", "boiler", "airco")
    }
    for device, keys in prefixed.items():
        assert keys <= set(BASIS_KEYS[device]), device


async def test_old_step_ids_still_open(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    flow = hass.config_entries.options._progress[result["flow_id"]]
    # The hidden old ids are no menu entries; the flow still answers them.
    for old, new in (("ev_vehicle", "ev"), ("heating", "boiler")):
        shown = await getattr(flow, f"async_step_{old}")()
        assert shown["type"] is FlowResultType.FORM
        assert shown["step_id"] == new


async def test_stored_values_survive_a_save_of_each_device_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    stored: dict[str, Any] = {
        "ev_control_enabled": True,
        "boiler_control_enabled": True,
        "airco_control_enabled": True,
        "ev_charger_entity": "sensor.synthetic_charger",
        "ev_charger_device": "synthetic_ev_device",
        "ev_charge_switch_entity": "switch.synthetic_charge",
        "ev_current_number_entity": "number.synthetic_current",
        "ev_power_number_entity": "number.synthetic_power",
        "ev_mode_select_entity": "select.synthetic_mode",
        "boiler_device": "synthetic_boiler_device",
        "airco_device": "synthetic_airco_device",
        "future_option": "keep",
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    for page in ("ev", "boiler", "airco", "preferences"):
        result = await hass.config_entries.options.async_init(
            setup_integration.entry_id
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
        payload = {
            str(m): m.default()
            for m in result["data_schema"].schema
            if m.default is not vol.UNDEFINED
        }
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY, (page, result)
        for key, value in stored.items():
            assert setup_integration.options[key] == value, (page, key)
