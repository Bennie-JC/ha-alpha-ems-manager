"""Economics, supplier, supplier_advanced and advanced keep stored values.

A key absent from the submitted page keeps its stored value; it is cleared only
through its ``clear_<key>`` checkbox (the token also through an empty string).
Synthetic values only.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    _ADVANCED_METER_KEYS,
    _ECONOMICS_CLEARABLE,
    _LEARNED_OVERRIDE_KEYS,
    _SUPPLIER_ADVANCED_CLEARABLE,
)
from custom_components.alpha_ems_manager.const import (
    CONF_CONTRACT_ID,
    CONF_ENTSOE_TOKEN,
    CONF_EXPORT_FLOOR_EUR_KWH,
    CONF_SUPPLIER_ID,
    CONF_USER_TERMS,
)

from .test_tariff_options_flow import open_economics

TOKEN = "synthetic-token-0000"
ECONOMICS_VALUES: dict[str, Any] = {
    "max_export_kw": 4.5,
    "battery_investment_eur": 1234.0,
    "battery_subsidy_eur": 100.0,
    "other_one_time_credit_eur": 50.0,
    "battery_investment_date": "2026-01-01",
    "boiler_investment_eur": 300.0,
    "pv_investment_eur": 4000.0,
    "heat_pump_investment_eur": 5000.0,
    # #3915: optional per-phase main fuse, clearable like the other optionals.
    "grid_connection_a_per_phase": 25.0,
    "grid_phase_power_entity_l1": "sensor.p1_l1",
    "grid_phase_power_entity_l2": "sensor.p1_l2",
    "grid_phase_power_entity_l3": "sensor.p1_l3",
}
STATUTORY_VALUES: dict[str, Any] = {
    "energy_tax_eur_kwh": 0.11,
    "export_tax_refund_eur_kwh": 0.02,
    "feed_in_fee_eur_kwh": 0.03,
    "export_floor_eur_kwh": 0.01,
}
TERMS = {"confirmations": [], "marker": "synthetic"}


def _store(hass: HomeAssistant, entry: MockConfigEntry, values: dict[str, Any]) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **values})


async def _submit(
    hass: HomeAssistant, entry: MockConfigEntry, step: str, payload: dict[str, Any]
) -> dict[str, Any]:
    form = await open_economics(hass, entry.entry_id, step)
    assert form["type"] is FlowResultType.FORM
    return await hass.config_entries.options.async_configure(form["flow_id"], payload)


def test_clearable_lists_cover_the_documented_optional_fields() -> None:
    assert set(_ECONOMICS_CLEARABLE) == set(ECONOMICS_VALUES)
    assert set(_SUPPLIER_ADVANCED_CLEARABLE) == set(STATUTORY_VALUES)


async def test_economics_absent_fields_keep_stored_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, ECONOMICS_VALUES)
    result = await _submit(hass, setup_integration, "economics", {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in ECONOMICS_VALUES.items():
        assert setup_integration.options[key] == value


@pytest.mark.parametrize("key", sorted(ECONOMICS_VALUES))
async def test_economics_clear_checkbox_clears_only_that_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    _store(hass, setup_integration, ECONOMICS_VALUES)
    result = await _submit(hass, setup_integration, "economics", {f"clear_{key}": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert key not in setup_integration.options
    assert not any(k.startswith("clear_") for k in setup_integration.options)
    for other, value in ECONOMICS_VALUES.items():
        if other != key:
            assert setup_integration.options[other] == value


async def test_economics_saves_phase_sensors_and_serialises_stored_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(
        hass,
        setup_integration,
        "economics",
        {"grid_phase_power_entity_l2": "sensor.p1_l2"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["grid_phase_power_entity_l2"] == "sensor.p1_l2"
    assert "grid_phase_power_entity_l1" not in setup_integration.options


async def test_supplier_absent_keeps_supplier_contract_and_user_terms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(
        hass,
        setup_integration,
        {
            CONF_SUPPLIER_ID: "zonneplan",
            CONF_CONTRACT_ID: "dynamic",
            CONF_USER_TERMS: TERMS,
        },
    )
    result = await _submit(hass, setup_integration, "supplier", {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_SUPPLIER_ID] == "zonneplan"
    assert setup_integration.options[CONF_CONTRACT_ID] == "dynamic"
    assert setup_integration.options[CONF_USER_TERMS] == TERMS


async def test_supplier_clear_contract_keeps_supplier_and_terms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(
        hass,
        setup_integration,
        {
            CONF_SUPPLIER_ID: "zonneplan",
            CONF_CONTRACT_ID: "dynamic",
            CONF_USER_TERMS: TERMS,
        },
    )
    result = await _submit(
        hass, setup_integration, "supplier", {f"clear_{CONF_CONTRACT_ID}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_CONTRACT_ID not in setup_integration.options
    assert setup_integration.options[CONF_SUPPLIER_ID] == "zonneplan"
    assert setup_integration.options[CONF_USER_TERMS] == TERMS


async def test_supplier_clear_checkbox_drops_supplier_contract_and_terms(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(
        hass,
        setup_integration,
        {
            CONF_SUPPLIER_ID: "zonneplan",
            CONF_CONTRACT_ID: "dynamic",
            CONF_USER_TERMS: TERMS,
        },
    )
    result = await _submit(
        hass, setup_integration, "supplier", {f"clear_{CONF_SUPPLIER_ID}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID, CONF_USER_TERMS):
        assert key not in setup_integration.options


async def test_supplier_advanced_absent_fields_keep_stored_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, STATUTORY_VALUES)
    result = await _submit(hass, setup_integration, "supplier_advanced", {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in STATUTORY_VALUES.items():
        assert setup_integration.options[key] == value


@pytest.mark.parametrize("key", sorted(STATUTORY_VALUES))
async def test_supplier_advanced_clear_checkbox_clears_only_that_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    _store(hass, setup_integration, STATUTORY_VALUES)
    result = await _submit(
        hass, setup_integration, "supplier_advanced", {f"clear_{key}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    if key == CONF_EXPORT_FLOOR_EUR_KWH:
        # An empty floor is the default (off), stored explicitly.
        assert setup_integration.options[key] == ""
    else:
        assert key not in setup_integration.options
    for other, value in STATUTORY_VALUES.items():
        if other != key:
            assert setup_integration.options[other] == value


ADVANCED_STORED: dict[str, Any] = {
    **{key: f"sensor.synthetic_{key}" for key in _ADVANCED_METER_KEYS},
    "battery_efficiency_override": 80.0,
    "boiler_kwh_day_override": 5.0,
    "ev_kwh_day_override": 7.0,
    "netting_ytd_balance_kwh": 250.0,
    "netting_baseline_kwh": 120.0,
    "netting_baseline_date": "2026-07-01",
    "netting_period_start_month": 7,
    "netting_period_start_day": 1,
    "grid_power_alt_entity": "sensor.synthetic_grid_alt",
    "pv_power_alt_entity": "sensor.synthetic_pv_alt",
    CONF_ENTSOE_TOKEN: TOKEN,
}
ADVANCED_CLEARABLE = (*_ADVANCED_METER_KEYS, *_LEARNED_OVERRIDE_KEYS)
# The netting baseline is one pair: clearing one half alone is refused with
# netting_baseline_incomplete (tests/test_options_advanced.py), so its clear
# checkbox is ticked for both halves together.
NETTING_BASELINE_PAIR = ("netting_baseline_kwh", "netting_baseline_date")


async def test_advanced_token_only_submit_keeps_meters_and_overrides(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, ADVANCED_STORED)
    result = await _submit(
        hass,
        setup_integration,
        "advanced",
        {CONF_ENTSOE_TOKEN: "synthetic-token-1111"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_ENTSOE_TOKEN] == "synthetic-token-1111"
    for key in ADVANCED_CLEARABLE:
        assert setup_integration.options[key] == ADVANCED_STORED[key]


async def test_advanced_absent_everything_keeps_values_and_token(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, ADVANCED_STORED)
    result = await _submit(hass, setup_integration, "advanced", {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in ADVANCED_STORED.items():
        assert setup_integration.options[key] == value
    # The own price service has no switch: it stays built.
    assert setup_integration.runtime_data.price_service is not None


async def test_advanced_empty_token_clears_the_token(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, ADVANCED_STORED)
    result = await _submit(hass, setup_integration, "advanced", {CONF_ENTSOE_TOKEN: ""})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert not setup_integration.options.get(CONF_ENTSOE_TOKEN)
    for key in ADVANCED_CLEARABLE:
        assert setup_integration.options[key] == ADVANCED_STORED[key]


async def test_advanced_redacted_token_keeps_the_stored_token(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, ADVANCED_STORED)
    result = await _submit(
        hass, setup_integration, "advanced", {CONF_ENTSOE_TOKEN: REDACTED}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_ENTSOE_TOKEN] == TOKEN


@pytest.mark.parametrize("key", ADVANCED_CLEARABLE)
async def test_advanced_clear_checkbox_clears_only_that_field_to_none(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    cleared = NETTING_BASELINE_PAIR if key in NETTING_BASELINE_PAIR else (key,)
    _store(hass, setup_integration, ADVANCED_STORED)
    result = await _submit(
        hass, setup_integration, "advanced", {f"clear_{k}": True for k in cleared}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for k in cleared:
        assert setup_integration.options[k] is None
    for other in ADVANCED_CLEARABLE:
        if other not in cleared:
            assert setup_integration.options[other] == ADVANCED_STORED[other]
    assert setup_integration.options[CONF_ENTSOE_TOKEN] == TOKEN
