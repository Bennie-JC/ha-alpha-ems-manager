"""EV options: defaults off, existing settings preserved, no version bump."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import _EV_VEHICLE_KEYS
from custom_components.alpha_ems_manager.const import (
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_DEPARTURE_TIME,
    CONF_EV_HOLD_WHEN_IDLE_ENABLED,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_PLANNING_ENABLED,
    CONF_EV_PLUG_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_EV_POWER_MAX_W,
    CONF_EV_POWER_MIN_W,
    CONF_EV_REQUIRE_EXIT_CHECKS,
    CONF_EV_REQUIRED_ENERGY_KWH,
    CONF_EV_SHADOW_JOINT_ENABLED,
    CONF_EV_SOC_AGE_ENTITY,
    CONF_EV_SOC_MAX_AGE_MIN,
    CONFIG_ENTRY_VERSION,
    DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED,
    DEFAULT_EV_PLANNING_ENABLED,
    DEFAULT_EV_REQUIRE_EXIT_CHECKS,
    DEFAULT_EV_SHADOW_JOINT_ENABLED,
)
from custom_components.alpha_ems_manager.ems.ev.const import (
    CONF_EV_CHARGE_SWITCH_ENTITY,
    CONF_EV_CURRENT_NUMBER_ENTITY,
    CONF_EV_ENERGY_ADDED_ENTITY,
    CONF_EV_MODE_SELECT_ENTITY,
    CONF_EV_POWER_NUMBER_ENTITY,
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
    EV_DEPARTURE_DAY_KEYS,
)

NEW_ENTITY_KEYS = {
    CONF_EV_PLUG_ENTITY,
    CONF_EV_SOC_AGE_ENTITY,
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
    CONF_EV_ENERGY_ADDED_ENTITY,
}
#: Write targets: not on the EV page, they live on the control targets page.
WRITE_KEYS = {
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_CHARGE_SWITCH_ENTITY,
    CONF_EV_CURRENT_NUMBER_ENTITY,
    CONF_EV_POWER_NUMBER_ENTITY,
    CONF_EV_MODE_SELECT_ENTITY,
}

EV_KEYS = {
    "ev_charge_stop_enabled",
    "ev_charge_stop_time",
    CONF_EV_POWER_ENTITY,
    CONF_EV_PLANNING_ENABLED,
    CONF_EV_SHADOW_JOINT_ENABLED,
    CONF_EV_HOLD_WHEN_IDLE_ENABLED,
    CONF_EV_REQUIRE_EXIT_CHECKS,
    CONF_EV_DEPARTURE_TIME,
    CONF_EV_REQUIRED_ENERGY_KWH,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_POWER_MIN_W,
    CONF_EV_POWER_MAX_W,
    *NEW_ENTITY_KEYS,
    "ev_charge_limit_entity",
    CONF_EV_CONTROL_STAGE,
    CONF_EV_SOC_MAX_AGE_MIN,
    *_EV_VEHICLE_KEYS,
}


async def open_ev(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    assert "ev" in result["menu_options"]
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "ev"}
    )


def test_planning_default_is_off_and_version_unchanged() -> None:
    assert DEFAULT_EV_PLANNING_ENABLED is False
    assert DEFAULT_EV_SHADOW_JOINT_ENABLED is False
    assert CONFIG_ENTRY_VERSION == 2


async def test_the_form_shows_defaults_with_planning_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    # The migration already stores the stage (shadow); nothing else is stored.
    assert not (EV_KEYS - {CONF_EV_CONTROL_STAGE}) & set(setup_integration.options)
    assert setup_integration.options[CONF_EV_CONTROL_STAGE] == "shadow"
    result = await open_ev(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "ev"
    schema = result["data_schema"]
    assert {str(k) for k in schema.schema if not str(k).startswith("clear_")} == EV_KEYS
    defaults = {
        str(k): k.default() for k in schema.schema if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_EV_PLANNING_ENABLED] is False
    assert defaults[CONF_EV_SHADOW_JOINT_ENABLED] is False
    assert defaults[CONF_EV_HOLD_WHEN_IDLE_ENABLED] is False
    assert DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED is False
    assert defaults[CONF_EV_REQUIRE_EXIT_CHECKS] is False
    assert DEFAULT_EV_REQUIRE_EXIT_CHECKS is False
    assert not WRITE_KEYS & {str(k) for k in schema.schema}
    assert CONF_EV_CONTROL_ENABLED not in {str(k) for k in schema.schema}


async def test_saving_keeps_every_other_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "future_option": "keep me"},
    )
    await hass.async_block_till_done()
    before_options = dict(setup_integration.options)
    before_data = dict(setup_integration.data)

    result = await open_ev(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: True,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    after = setup_integration.options
    assert {k: v for k, v in after.items() if k not in (*EV_KEYS, "value_origin")} == {
        k: v
        for k, v in before_options.items()
        if k not in (CONF_EV_CONTROL_STAGE, "value_origin")
    }
    assert after[CONF_EV_CONTROL_STAGE] == before_options[CONF_EV_CONTROL_STAGE]
    assert after[CONF_EV_PLANNING_ENABLED] is True
    assert CONF_EV_CONTROL_ENABLED not in after
    assert after[CONF_EV_POWER_MAX_W] == 7400
    assert dict(setup_integration.data) == before_data
    assert setup_integration.version == 2


async def test_min_power_above_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_ev(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_POWER_MIN_W: 8000,
            CONF_EV_POWER_MAX_W: 2000,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_EV_POWER_MIN_W: "ev_power_min_above_max"}


async def test_options_form_has_no_boiler_forecast_field(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_ev(hass, setup_integration.entry_id)
    keys = {str(k) for k in result["data_schema"].schema}
    assert "boiler_forecast_enabled" not in keys


async def test_stored_boiler_forecast_key_survives_options_save(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "boiler_forecast_enabled": True},
    )
    await hass.async_block_till_done()
    result = await open_ev(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options["boiler_forecast_enabled"] is True


async def test_new_entity_fields_are_optional_and_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    schema = (await open_ev(hass, setup_integration.entry_id))["data_schema"]
    optional = {str(k) for k in schema.schema if isinstance(k, vol.Optional)}
    assert optional >= NEW_ENTITY_KEYS

    result = await open_ev(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
            CONF_EV_SOC_ENTITY: "sensor.car_battery",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EV_SOC_ENTITY] == "sensor.car_battery"
    assert CONF_EV_MODE_SELECT_ENTITY not in setup_integration.options


async def test_detected_entities_are_only_suggested_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.states.async_set(
        "sensor.car_battery",
        "55",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    result = await open_ev(hass, setup_integration.entry_id)
    suggested = {
        str(k): (k.description or {}).get("suggested_value")
        for k in result["data_schema"].schema
    }
    assert suggested[CONF_EV_SOC_ENTITY] == "sensor.car_battery"
    assert CONF_EV_SOC_ENTITY not in setup_integration.options


async def _open_vehicle(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "ev"}
    )


_VEHICLE = {
    "ev_battery_kwh": 60.0,
    "ev_min_soc": 20,
    "ev_target_soc": 80,
    "ev_charge_efficiency": 90,
    "ev_phases": "3",
}


async def test_vehicle_step_stores_values_and_leaves_weekdays_empty(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _open_vehicle(hass, setup_integration.entry_id)
    assert result["step_id"] == "ev"
    for key in EV_DEPARTURE_DAY_KEYS:
        assert not any(
            str(k) == key and k.default is not vol.UNDEFINED
            for k in result["data_schema"].schema
        )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **_VEHICLE,
            "ev_departure_mon": "06:30:00",
            "ev_grid_import_limit_kw": 7.5,
            "ev_window_start": "22:00:00",
            "ev_window_end": "06:00:00",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts["ev_min_soc"] == 0.2 and "ev_charge_limit" not in opts
    assert opts["ev_phases"] == 3
    assert opts["ev_departure_mon"] == "06:30:00"
    assert "ev_departure_tue" not in opts
    assert opts["ev_grid_import_limit_kw"] == 7.5
    assert opts["ev_window_start"] == "22:00:00"
    assert opts["ev_window_end"] == "06:00:00"
    assert CONF_EV_DEPARTURE_TIME in opts


async def test_vehicle_step_clears_a_weekday_and_keeps_legacy_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_DEPARTURE_TIME: "07:15:00",
            "ev_departure_mon": "06:00:00",
            "future_option": "keep me",
        },
    )
    result = await _open_vehicle(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_VEHICLE, "clear_ev_departure_mon": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "ev_departure_mon" not in setup_integration.options
    assert setup_integration.options[CONF_EV_DEPARTURE_TIME] == "07:15:00"
    assert setup_integration.options["future_option"] == "keep me"


async def test_departure_and_energy_are_on_the_ev_page_only(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: Any,
) -> None:
    """The ev page owns the departure and energy; preferences keeps the slider."""
    ev = await open_ev(hass, setup_integration.entry_id)
    assert {CONF_EV_DEPARTURE_TIME, CONF_EV_REQUIRED_ENERGY_KWH} <= {
        str(k) for k in ev["data_schema"].schema
    }
    menu = await hass.config_entries.options.async_init(setup_integration.entry_id)
    prefs = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "preferences"}
    )
    assert {str(k) for k in prefs["data_schema"].schema} == {"savings_vs_comfort"}


async def test_the_old_vehicle_step_id_opens_the_ev_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    menu = await hass.config_entries.options.async_init(setup_integration.entry_id)
    # The hidden old step id is no menu entry any more; call the flow directly.
    flow = hass.config_entries.options._progress[menu["flow_id"]]
    result = await flow.async_step_ev_vehicle()
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "ev"


async def test_stored_ev_values_survive_a_save_of_the_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    stored = {
        "ev_charger_entity": "sensor.synthetic_charger",
        "ev_charger_device": "synthetic_device",
        "ev_charge_switch_entity": "switch.synthetic_charge",
        "ev_control_enabled": True,
        "ev_departure_time": "07:15:00",
        "ev_departure_mon": "06:00:00",
    }
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await _open_vehicle(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_VEHICLE, "ev_departure_mon": "06:00:00"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in stored.items():
        assert setup_integration.options[key] == value, key


@pytest.mark.parametrize(
    ("override", "field", "error"),
    [
        ({"ev_min_soc": 85}, "ev_min_soc", "ev_min_soc_above_target"),
        ({"ev_manual_km": 50}, "ev_kwh_per_100km", "ev_consumption_required"),
    ],
)
async def test_vehicle_step_rejects_invalid_combinations(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    override: dict[str, Any],
    field: str,
    error: str,
) -> None:
    result = await _open_vehicle(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_VEHICLE, **override}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}
    assert "ev_min_soc" not in setup_integration.options


pytestmark = pytest.mark.usefixtures("full_profile")


@pytest.mark.parametrize("value", [True, False])
async def test_shadow_joint_option_round_trips_and_serialises(
    hass: HomeAssistant, setup_integration: MockConfigEntry, value: bool
) -> None:
    result = await open_ev(hass, setup_integration.entry_id)
    # Serialise the form the way the frontend does (lesson 5eff5ec0).
    serialised = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(serialised)
    field = next(f for f in serialised if f["name"] == CONF_EV_SHADOW_JOINT_ENABLED)
    assert field["required"] is True
    assert field["default"] is False

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_SHADOW_JOINT_ENABLED: value,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_EV_SHADOW_JOINT_ENABLED] is value
    assert setup_integration.options[CONF_EV_CONTROL_STAGE] == "shadow"


async def test_car_limit_options_serialise_and_round_trip(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_ev(hass, setup_integration.entry_id)
    # Serialise the form the way the frontend does (lesson 5eff5ec0).
    serialised = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(serialised)
    entity = next(f for f in serialised if f["name"] == "ev_charge_limit_entity")
    assert entity["optional"] is True
    flag = next(f for f in serialised if f["name"] == "ev_target_soc_override")
    assert flag["required"] is True and flag["default"] is False

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_EV_PLANNING_ENABLED: False,
            CONF_EV_POWER_MIN_W: 1400,
            CONF_EV_POWER_MAX_W: 7400,
            "ev_charge_limit_entity": "number.car_limit",
            "ev_target_soc_override": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options["ev_charge_limit_entity"] == "number.car_limit"
    assert setup_integration.options["ev_target_soc_override"] is True


async def _ev_fields(hass, entry_id):
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from .test_config_flow import open_options

    result = await open_options(hass, entry_id, "ev")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    return result, {f["name"]: f for f in fields}


async def test_energy_field_is_hidden_when_a_soc_entity_is_linked(
    hass, setup_integration
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_REQUIRED_ENERGY_KWH: 100,
            "ev_soc_entity": "sensor.car_soc",
        },
    )
    result, fields = await _ev_fields(hass, setup_integration.entry_id)
    assert CONF_EV_REQUIRED_ENERGY_KWH not in fields
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"].name == "CREATE_ENTRY"
    assert setup_integration.options[CONF_EV_REQUIRED_ENERGY_KWH] == 100


async def test_energy_field_is_optional_and_suggested_without_a_soc_entity(
    hass, setup_integration
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_REQUIRED_ENERGY_KWH: 42.0,
            "ev_soc_entity": None,
        },
    )
    result, fields = await _ev_fields(hass, setup_integration.entry_id)
    energy = fields[CONF_EV_REQUIRED_ENERGY_KWH]
    assert energy["optional"] is True
    assert energy["description"]["suggested_value"] == 42.0
    # Frontend-style submit that omits the field keeps the stored value.
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"].name == "CREATE_ENTRY"
    assert setup_integration.options[CONF_EV_REQUIRED_ENERGY_KWH] == 42.0


async def _submit_energy_entity(hass, entry, value):
    result, _ = await _ev_fields(hass, entry.entry_id)
    # The frontend omits an emptied entity field.
    data = {} if value is None else {CONF_EV_ENERGY_ADDED_ENTITY: value}
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


async def test_battery_counter_is_rejected_as_energy_added_entity(
    hass, setup_integration
) -> None:
    hass.states.async_set(
        "sensor.inverter_today_s_energy_charge_battery",
        "5",
        {"unit_of_measurement": "kWh", "device_class": "energy"},
    )
    result = await _submit_energy_entity(
        hass, setup_integration, "sensor.inverter_today_s_energy_charge_battery"
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_EV_ENERGY_ADDED_ENTITY: "ev_energy_is_battery_counter"
    }
    assert CONF_EV_ENERGY_ADDED_ENTITY not in setup_integration.options
    # The re-shown form still serialises like the frontend does.
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )


async def test_stored_battery_counter_is_validated_when_absent_from_input(
    hass, setup_integration
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_ENERGY_ADDED_ENTITY: "sensor.house_battery_energy_charge",
        },
    )
    result, _ = await _ev_fields(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["errors"] == {
        CONF_EV_ENERGY_ADDED_ENTITY: "ev_energy_is_battery_counter"
    }


@pytest.mark.parametrize("value", ["sensor.charger_energy_session", None])
async def test_charger_session_sensor_and_empty_value_are_accepted(
    hass, setup_integration, value
) -> None:
    hass.states.async_set(
        "sensor.charger_energy_session", "1", {"unit_of_measurement": "kWh"}
    )
    result = await _submit_energy_entity(hass, setup_integration, value)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    if value:
        assert setup_integration.options[CONF_EV_ENERGY_ADDED_ENTITY] == value
