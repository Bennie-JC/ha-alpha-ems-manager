"""Basis versus advanced option keys of the battery, grid and solar pages.

The two constants are the table of this change: per page, the keys a consumer
sees on the page (basis) and the technical keys that live on the Advanced page.
Each key is on exactly one page; stored option keys never change.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

BASIS_KEYS: dict[str, tuple[str, ...]] = {
    "battery": (
        "battery_soc_entity",
        "battery_power_entity",
        "battery_power_sign",
        "battery_capacity_kwh",
        "battery_min_soc_percent",
        "battery_max_charge_kw",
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
}

#: Technical keys that belong to the Advanced page, with the page they came from.
ADVANCED_KEYS: dict[str, tuple[str, ...]] = {
    "battery": (),
    "grid": (
        "daily_house_load_entity",
        "grid_import_energy_entity",
        "grid_export_energy_entity",
        "grid_power_alt_entity",
        "grid_source_override",
    ),
    "solar": (
        "pv_power_alt_entity",
        "pv_source_override",
    ),
}

# Conditionally rendered: needs a Solcast entry (and readable sites).
_CONDITIONAL = {"selected_solcast_site_ids"}
_ADVANCED_MOVED = {
    "daily_house_load_entity",
    "grid_import_energy_entity",
    "grid_export_energy_entity",
}


def _all(table: dict[str, tuple[str, ...]]) -> list[str]:
    return [key for keys in table.values() for key in keys]


def test_every_key_is_in_exactly_one_list() -> None:
    keys = _all(BASIS_KEYS) + _all(ADVANCED_KEYS)
    assert len(keys) == len(set(keys))


async def _page_keys(hass: HomeAssistant, entry_id: str, page: str) -> list[str]:
    result = await hass.config_entries.options.async_init(entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": page}
    )
    assert result["type"] is FlowResultType.FORM
    return [str(marker) for marker in result["data_schema"].schema]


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
    keys = await _page_keys(hass, setup_integration.entry_id, "advanced")
    assert set(_all(ADVANCED_KEYS)) <= set(keys)
    assert not set(keys) & set(_all(BASIS_KEYS))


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
