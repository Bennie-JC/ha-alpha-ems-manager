"""Options flow Advanced page: read-only learned values and their overrides."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import _LEARNED_OVERRIDE_KEYS
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_NETTING_YTD_BALANCE_KWH,
    CONF_OWN_PRICE_SOURCE_ENABLED,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    resolve_coordinator_efficiency,
)
from custom_components.alpha_ems_manager.setup_profile import set_profile_provider

from .test_config_flow import open_options


@pytest.fixture(autouse=True)
def _reset_profile():
    yield
    set_profile_provider(None)


def _learned(round_trip: float | None, confidence: float | None) -> SimpleNamespace:
    conf = {} if confidence is None else {"round_trip": confidence}
    return SimpleNamespace(round_trip=round_trip, confidence=conf, windows_valid=6)


async def test_advanced_page_has_only_optional_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["type"] is FlowResultType.FORM
    schema = result["data_schema"].schema
    assert {str(k) for k in schema if not str(k).startswith("clear_")} == {
        *_LEARNED_OVERRIDE_KEYS,
        "grid_source_override",
        "pv_source_override",
        # Meters moved here from the grid page (see ADVANCED_KEYS).
        "daily_house_load_entity",
        "grid_import_energy_entity",
        "grid_export_energy_entity",
        "battery_charge_energy_entity",
        "battery_discharge_energy_entity",
        "minimum_trade_gain_eur",
        "grid_charge_margin_eur_per_kwh",
        "battery_throughput_cost_eur_per_kwh",
        "battery_export_margin_eur_per_kwh",
        "export_uncertainty_cap_eur_per_kwh",
        "own_price_source_enabled",
        "own_price_source_order",
        "entsoe_token",
        "price_retention_days",
    }
    assert all(type(marker).__name__ == "Optional" for marker in schema)


async def test_overrides_live_only_on_the_advanced_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "battery")
    keys = {str(k) for k in result["data_schema"].schema}
    assert not keys & set(_LEARNED_OVERRIDE_KEYS)


async def test_learned_value_is_a_placeholder_not_a_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    setup_integration.runtime_data.learned_battery = _learned(0.92, 0.8)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["description_placeholders"]["learned_efficiency"] == (
        "92.0 % (confidence 80%)"
    )
    assert "learned_efficiency" not in {str(k) for k in result["data_schema"].schema}


async def test_not_learned_yet_placeholder(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    setup_integration.runtime_data.learned_battery = None
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    assert result["description_placeholders"]["learned_efficiency"] == (
        "not learned yet"
    )


async def test_override_is_saved_wins_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.learned_battery = _learned(0.92, 0.9)
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BATTERY_EFFICIENCY_OVERRIDE] == 80.0
    config = setup_integration.runtime_data.config
    assert config.battery_efficiency_override_percent == 80.0
    resolution = resolve_coordinator_efficiency(setup_integration.runtime_data)
    assert resolution.source == "override"
    assert resolution.value_pct == 80.0


async def test_cleared_override_is_stored_as_none_and_learned_wins(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0,
            CONF_BOILER_KWH_DAY_OVERRIDE: 5.0,
            CONF_EV_KWH_DAY_OVERRIDE: 7.0,
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_OWN_PRICE_SOURCE_ENABLED: False,
            **{f"clear_{key}": True for key in _LEARNED_OVERRIDE_KEYS},
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in _LEARNED_OVERRIDE_KEYS:
        assert setup_integration.options[key] is None
    coordinator: Any = setup_integration.runtime_data
    assert coordinator.config.battery_efficiency_override_percent is None
    coordinator.learned_battery = _learned(0.92, 0.9)
    assert resolve_coordinator_efficiency(coordinator).source == "learned"


async def test_saving_advanced_keeps_unrelated_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "unrelated_key": "keep"},
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EV_KWH_DAY_OVERRIDE: 6.0}
    )
    assert setup_integration.options["unrelated_key"] == "keep"
    assert setup_integration.options[CONF_EV_KWH_DAY_OVERRIDE] == 6.0


async def test_empty_advanced_submit_keeps_meters_and_overrides(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    stored = {
        CONF_BATTERY_EFFICIENCY_OVERRIDE: 80.0,
        CONF_EV_KWH_DAY_OVERRIDE: 7.0,
        CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.daily_load",
        CONF_GRID_IMPORT_ENERGY_ENTITY: "sensor.import",
        "unrelated_key": "keep",
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in stored.items():
        assert setup_integration.options[key] == value


async def test_only_cleared_meter_is_cleared_when_other_field_present(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_DAILY_HOUSE_LOAD_ENTITY: "sensor.daily_load",
        },
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_OWN_PRICE_SOURCE_ENABLED: False,
            f"clear_{CONF_DAILY_HOUSE_LOAD_ENTITY}": True,
        },
    )
    assert setup_integration.options[CONF_DAILY_HOUSE_LOAD_ENTITY] is None


async def test_advanced_form_serialises_like_the_frontend(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_export_margin_field_defaults_and_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.const import (
        CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    )

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    keys = {str(k): k for k in result["data_schema"].schema}
    marker = keys[CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH]
    assert marker.description["suggested_value"] == 0.02
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: 0.0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH] == 0.0


async def test_netting_ytd_balance_is_saved_and_reaches_the_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NETTING_YTD_BALANCE_KWH: 250.0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] == 250.0
    assert setup_integration.runtime_data.config.netting_ytd_balance_kwh == 250.0


@pytest.mark.parametrize("bad", [-1.0, "abc", -0.01])
async def test_netting_ytd_balance_rejects_negative_and_non_numeric(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad: Any
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_NETTING_YTD_BALANCE_KWH: bad}
        )
    assert CONF_NETTING_YTD_BALANCE_KWH not in setup_integration.options


async def test_netting_ytd_balance_absent_keeps_and_clear_unsets(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_NETTING_YTD_BALANCE_KWH: 250.0},
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EV_KWH_DAY_OVERRIDE: 6.0}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] == 250.0
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {f"clear_{CONF_NETTING_YTD_BALANCE_KWH}": True}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_NETTING_YTD_BALANCE_KWH] is None
    assert setup_integration.runtime_data.config.netting_ytd_balance_kwh is None


async def test_netting_ytd_balance_form_serialises_like_the_frontend(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_NETTING_YTD_BALANCE_KWH: 250.0},
    )
    await hass.async_block_till_done()
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    out = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(out)
    field = next(f for f in out if f["name"] == CONF_NETTING_YTD_BALANCE_KWH)
    assert field["description"]["suggested_value"] == 250.0
    assert f"clear_{CONF_NETTING_YTD_BALANCE_KWH}" in {f["name"] for f in out}
