"""Battery, grid, solar and EV options steps keep a stored value when a field is absent.

The frontend omits an emptied field, so absence never means "clear". A value is
cleared only through its ``clear_<key>`` checkbox (or an empty string), a cleared
entity key is stored as an explicit ``None`` that shadows ``entry.data``, and a
``REDACTED`` value never overwrites anything. Synthetic entity ids only.
"""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous_serialize
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_SOC_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_FRANK_ENTRY_ID,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HAS_PV,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
    CONF_SOLCAST_ENTRY_ID,
    CONF_USE_PV_FORECAST,
    DEFAULT_BATTERY_POWER_SIGN,
    DEFAULT_GRID_POWER_SIGN,
    DOMAIN_FRANK,
)
from custom_components.alpha_ems_manager.ems.ev.const import (
    CONF_EV_GRID_IMPORT_LIMIT_KW,
    CONF_EV_KWH_PER_100KM,
    CONF_EV_MANUAL_KM,
    CONF_EV_MANUAL_KWH,
    EV_DEPARTURE_DAY_KEYS,
)
from custom_components.alpha_ems_manager.options_merge import merge_options

from .conftest import (
    BATTERY_POWER,
    BATTERY_SOC,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
    set_sensor,
)
from .test_config_flow import open_options

EV_POWER = "sensor.synthetic_ev_power"
SOLCAST_ID = "synthetic-solcast-entry"

_EV_REQUIRED = {
    "ev_battery_kwh": 60.0,
    "ev_min_soc": 20,
    "ev_target_soc": 80,
    "ev_charge_limit": 90,
    "ev_charge_efficiency": 90,
    "ev_phases": "3",
}
_EV_OPTIONAL = {
    CONF_EV_POWER_ENTITY: EV_POWER,
    EV_DEPARTURE_DAY_KEYS[0]: "06:00:00",
    CONF_EV_MANUAL_KWH: 12.0,
    CONF_EV_MANUAL_KM: 100.0,
    CONF_EV_KWH_PER_100KM: 18.0,
    CONF_EV_GRID_IMPORT_LIMIT_KW: 3.5,
}

BATTERY_BASE = {
    CONF_BATTERY_SOC_ENTITY: BATTERY_SOC,
    CONF_BATTERY_POWER_ENTITY: BATTERY_POWER,
    CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
}
GRID_BASE = {
    CONF_HOUSE_LOAD_ENTITY: HOUSE_LOAD,
    CONF_GRID_POWER_ENTITY: GRID_POWER,
    CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
}
SOLAR_BASE = {CONF_HAS_PV: True, CONF_USE_PV_FORECAST: False}

BATTERY_HARDWARE = {
    CONF_BATTERY_CAPACITY_KWH: 12.0,
    CONF_BATTERY_MAX_CHARGE_KW: 6.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 6.5,
}


def _serialise(result: dict[str, Any]) -> None:
    """Serialise the form like the frontend does (lesson 5eff5ec0)."""
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )


async def _submit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    page: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    result = await open_options(hass, entry.entry_id, page)
    assert result["type"] is FlowResultType.FORM
    _serialise(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    await hass.async_block_till_done()
    return result


def _store(hass: HomeAssistant, entry: MockConfigEntry, **values: Any) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **values})


# -- AC-1: an absent optional field keeps its stored value --------------------


async def test_battery_step_keeps_absent_hardware_figures(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, **BATTERY_HARDWARE)
    result = await _submit(hass, setup_integration, "battery", dict(BATTERY_BASE))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in BATTERY_HARDWARE.items():
        assert setup_integration.options[key] == value


async def test_grid_step_keeps_an_absent_frank_id(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    frank_id = frank_config_entry.entry_id
    _store(hass, setup_integration, **{CONF_FRANK_ENTRY_ID: frank_id})
    result = await _submit(hass, setup_integration, "grid", dict(GRID_BASE))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] == frank_id


async def test_solar_step_keeps_absent_pv_entity_and_solcast_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(
        hass,
        setup_integration,
        **{CONF_PV_POWER_ENTITY: PV_POWER, CONF_SOLCAST_ENTRY_ID: SOLCAST_ID},
    )
    result = await _submit(hass, setup_integration, "solar", dict(SOLAR_BASE))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_PV_POWER_ENTITY] == PV_POWER
    assert setup_integration.options[CONF_SOLCAST_ENTRY_ID] == SOLCAST_ID


# -- AC-2: the EV step keeps vehicle keys and the power entity ----------------


async def test_ev_step_keeps_absent_vehicle_keys_and_power_entity(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_sensor(hass, EV_POWER, 0, "W", "power")
    _store(hass, setup_integration, **_EV_OPTIONAL)
    result = await _submit(hass, setup_integration, "ev", {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in _EV_OPTIONAL.items():
        assert setup_integration.options[key] == value


async def test_ev_step_validates_manual_km_against_a_stored_consumption(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored kWh/100 km counts when the field is absent from the submission."""
    _store(hass, setup_integration, **{CONF_EV_KWH_PER_100KM: 18.0})
    result = await _submit(hass, setup_integration, "ev", {CONF_EV_MANUAL_KM: 50.0})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EV_KWH_PER_100KM] == 18.0


# -- AC-3: the clear checkbox clears; entity keys become an explicit None -----


@pytest.mark.parametrize(
    ("page", "base", "key", "stored"),
    [
        ("battery", BATTERY_BASE, CONF_BATTERY_CAPACITY_KWH, 12.0),
        ("battery", BATTERY_BASE, CONF_BATTERY_MAX_CHARGE_KW, 6.0),
        ("battery", BATTERY_BASE, CONF_BATTERY_MAX_DISCHARGE_KW, 6.5),
        ("solar", SOLAR_BASE, CONF_PV_POWER_ENTITY, PV_POWER),
        ("solar", SOLAR_BASE, CONF_SOLCAST_ENTRY_ID, SOLCAST_ID),
    ],
)
async def test_the_clear_checkbox_stores_an_explicit_none(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    page: str,
    base: dict[str, Any],
    key: str,
    stored: Any,
) -> None:
    _store(hass, setup_integration, **{key: stored})
    payload = {**base, f"clear_{key}": True}
    if page == "solar" and key == CONF_PV_POWER_ENTITY:
        payload[CONF_HAS_PV] = False
    result = await _submit(hass, setup_integration, page, payload)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Present and None, not removed: the effective configuration falls back to
    # entry.data, so a missing key would bring the original value back.
    assert key in setup_integration.options
    assert setup_integration.options[key] is None
    assert f"clear_{key}" not in setup_integration.options


async def test_the_clear_checkbox_clears_the_frank_id_when_offered(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    frank_id = frank_config_entry.entry_id
    _store(hass, setup_integration, **{CONF_FRANK_ENTRY_ID: frank_id})
    payload = {**GRID_BASE, f"clear_{CONF_FRANK_ENTRY_ID}": True}
    result = await _submit(hass, setup_integration, "grid", payload)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] is None


async def test_the_clear_checkbox_clears_the_ev_power_entity_to_none(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, **{CONF_EV_POWER_ENTITY: EV_POWER})
    result = await _submit(
        hass, setup_integration, "ev", {f"clear_{CONF_EV_POWER_ENTITY}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EV_POWER_ENTITY] is None


@pytest.mark.parametrize(
    "key",
    [
        *EV_DEPARTURE_DAY_KEYS,
        CONF_EV_MANUAL_KWH,
        CONF_EV_MANUAL_KM,
        CONF_EV_KWH_PER_100KM,
        CONF_EV_GRID_IMPORT_LIMIT_KW,
    ],
)
async def test_the_clear_checkbox_removes_an_optional_vehicle_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    stored = "06:00:00" if key in EV_DEPARTURE_DAY_KEYS else 10.0
    _store(hass, setup_integration, **{key: stored})
    result = await _submit(hass, setup_integration, "ev", {f"clear_{key}": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert key not in setup_integration.options


# -- AC-4: REDACTED never overwrites ------------------------------------------


async def test_redacted_never_overwrites_a_stored_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _store(hass, setup_integration, **{CONF_PV_POWER_ENTITY: PV_POWER})
    payload = {**SOLAR_BASE, CONF_PV_POWER_ENTITY: REDACTED}
    # The entity selector refuses the literal before the handler runs, so the
    # guard the steps rely on is exercised through the shared helper.
    merged = merge_options(
        setup_integration.options,
        payload,
        page_keys=list(payload),
        clearable=[CONF_PV_POWER_ENTITY],
        none_on_clear=[CONF_PV_POWER_ENTITY],
    )
    assert merged[CONF_PV_POWER_ENTITY] == PV_POWER


# -- AC-5: Frank id untouched when no Frank entry is offered ------------------


async def test_a_stale_frank_id_is_untouched_when_no_frank_entry_is_offered(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for entry in hass.config_entries.async_entries(DOMAIN_FRANK):
        await hass.config_entries.async_remove(entry.entry_id)
    _store(hass, setup_integration, **{CONF_FRANK_ENTRY_ID: "stale-id"})
    result = await open_options(hass, setup_integration.entry_id, "grid")
    names = {str(m) for m in result["data_schema"].schema}
    assert CONF_FRANK_ENTRY_ID not in names
    assert f"clear_{CONF_FRANK_ENTRY_ID}" not in names
    _serialise(result)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        dict(GRID_BASE),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] == "stale-id"


async def test_declaring_pv_while_clearing_the_pv_entity_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Validation sees the value after the save: an absent field keeps its value."""
    payload = {**SOLAR_BASE, f"clear_{CONF_PV_POWER_ENTITY}": True}
    result = await _submit(hass, setup_integration, "solar", payload)
    assert result["errors"] == {CONF_PV_POWER_ENTITY: "pv_entity_required"}
    assert setup_integration.options.get(CONF_PV_POWER_ENTITY, PV_POWER) == PV_POWER


# -- #2737: Frank id in entry data survives empty/None dropdown payloads ------


@pytest.mark.parametrize("payload_value", ["omitted", "", None])
async def test_frank_id_in_entry_data_is_not_shadowed_by_empty_dropdown(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
    payload_value: Any,
) -> None:
    frank_id = frank_config_entry.entry_id
    hass.config_entries.async_update_entry(
        setup_integration,
        data={**setup_integration.data, CONF_FRANK_ENTRY_ID: frank_id},
        options={
            k: v
            for k, v in setup_integration.options.items()
            if k != CONF_FRANK_ENTRY_ID
        },
    )
    payload = dict(GRID_BASE)
    if payload_value != "omitted":
        payload[CONF_FRANK_ENTRY_ID] = payload_value
    if payload_value != "omitted":
        # The select schema refuses an empty value before the merge runs, so
        # nothing is stored; the merge-level test below covers the helper.
        with pytest.raises(InvalidData):
            await _submit(hass, setup_integration, "grid", payload)
    else:
        result = await _submit(hass, setup_integration, "grid", payload)
        assert result["type"] is FlowResultType.CREATE_ENTRY
    resolved = setup_integration.options.get(
        CONF_FRANK_ENTRY_ID, setup_integration.data.get(CONF_FRANK_ENTRY_ID)
    )
    assert resolved == frank_id


@pytest.mark.parametrize("empty", ["", None])
def test_flag_only_key_ignores_empty_value_but_honours_the_flag(empty: Any) -> None:
    stored = {CONF_FRANK_ENTRY_ID: "abc"}
    kw = {
        "page_keys": [CONF_FRANK_ENTRY_ID],
        "clearable": (CONF_FRANK_ENTRY_ID,),
        "none_on_clear": (CONF_FRANK_ENTRY_ID,),
        "flag_only": (CONF_FRANK_ENTRY_ID,),
    }
    kept = merge_options(stored, {CONF_FRANK_ENTRY_ID: empty}, **kw)
    assert kept == {CONF_FRANK_ENTRY_ID: "abc"}
    cleared = merge_options(
        stored,
        {CONF_FRANK_ENTRY_ID: empty, f"clear_{CONF_FRANK_ENTRY_ID}": True},
        **kw,
    )
    assert cleared == {CONF_FRANK_ENTRY_ID: None}
