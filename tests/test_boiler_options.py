"""Boiler options in the control step: defaults, validation, upgrade safety."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    DEFAULT_BOILER_PLANNING_ENABLED,
    DEFAULT_BOILER_T_MAX_C,
)


async def _control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "boiler"}
    )


def _base() -> dict[str, Any]:
    return {}


async def test_defaults_are_documented_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_BOILER_PLANNING_ENABLED] is False
    assert defaults[CONF_BOILER_POWER_MAX_KW] == 2.0
    assert defaults[CONF_BOILER_VOLUME_L] == 200
    # The temperature limits are on the boiler page too.
    assert defaults[CONF_BOILER_T_MIN_C] == 45
    assert CONF_BOILER_TEMPERATURE_ENTITY not in defaults
    keys = {str(k) for k in result["data_schema"].schema}
    assert CONF_BOILER_TEMPERATURE_ENTITY in keys


async def test_t_min_above_t_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_BOILER_T_MIN_C] == 45
    assert defaults[CONF_BOILER_T_MAX_C] == 60
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**defaults, CONF_BOILER_T_MIN_C: 65, CONF_BOILER_T_MAX_C: 60},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}


def _serialise(result: dict[str, Any]) -> None:
    voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )


async def _submit(
    hass: HomeAssistant, entry_id: str, t_min: float, t_max: float
) -> dict[str, Any]:
    result = await _control(hass, entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    return await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**defaults, CONF_BOILER_T_MIN_C: t_min, CONF_BOILER_T_MAX_C: t_max},
    )


async def test_t_max_above_device_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 45, 61)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_t_max_above_device_max"}
    _serialise(result)


async def test_t_max_at_device_max_is_accepted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 45, 60)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BOILER_T_MAX_C] == 60


async def test_min_above_max_error_comes_first(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 70, 65)
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}


async def test_stored_65_must_be_fixed_in_the_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_BOILER_T_MAX_C: 65},
    )
    result = await _control(hass, setup_integration.entry_id)
    _serialise(result)
    submitted = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert submitted[CONF_BOILER_T_MAX_C] == 65
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submitted
    )
    assert result["errors"] == {"base": "boiler_t_max_above_device_max"}
    assert setup_integration.options[CONF_BOILER_T_MAX_C] == 65


async def test_saving_keeps_every_other_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **_base(),
            CONF_BOILER_PLANNING_ENABLED: True,
            CONF_BOILER_VOLUME_L: 300,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_BOILER_PLANNING_ENABLED] is True
    assert after[CONF_BOILER_VOLUME_L] == 300
    assert all(after[k] == v for k, v in before.items() if k in _kept(before))


def _kept(before: dict[str, Any]) -> set[str]:
    skip = {CONF_BOILER_TEMPERATURE_ENTITY, "value_origin"}
    return {k for k in before if k not in skip}


def test_boiler_planning_default_stays_off_and_t_max_is_60() -> None:
    assert DEFAULT_BOILER_PLANNING_ENABLED is False
    assert DEFAULT_BOILER_T_MAX_C == 60


async def test_stored_t_max_is_kept_after_setup_and_options_open(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_BOILER_T_MAX_C: 65}
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.options[CONF_BOILER_T_MAX_C] == 65
    result = await _control(hass, mock_config_entry.entry_id)
    shown = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert shown[CONF_BOILER_T_MAX_C] == 65
    assert mock_config_entry.options[CONF_BOILER_T_MAX_C] == 65


pytestmark = pytest.mark.usefixtures("full_profile")


# --- Boiler sensors on the boiler page (energy + power) ---------------------

import json  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from homeassistant.config_entries import ConfigEntryState  # noqa: E402

from custom_components.alpha_ems_manager import boiler_sources  # noqa: E402
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_BATTERY_POWER_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_DEVICE_POWER_ENTITIES,
    CONF_DEVICE_ROLES,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
)

_TRANSLATIONS = Path(boiler_sources.__file__).parent / "translations"
E_BOILER = "sensor.syn_boiler_kwh"
P_BOILER = "sensor.syn_boiler_w"
E_AIRCO = "sensor.syn_airco_kwh"
P_AIRCO = "sensor.syn_airco_w"
SHARED = "sensor.syn_shared_w"


def _opts(entry: MockConfigEntry, **extra: Any) -> dict[str, Any]:
    return {
        **entry.options,
        CONF_BOILER_ENERGY_ENTITY: E_BOILER,
        CONF_BOILER_POWER_ENTITY: P_BOILER,
        **extra,
    }


async def _form(hass: HomeAssistant, entry: MockConfigEntry, **options: Any):
    hass.config_entries.async_update_entry(entry, options=options)
    return await _control(hass, entry.entry_id)


def _defaults(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }


def _field(result: dict[str, Any], key: str) -> Any:
    return next(k for k in result["data_schema"].schema if str(k) == key)


async def _save_boiler(
    hass: HomeAssistant, result: dict[str, Any], **values: Any
) -> dict[str, Any]:
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {**_defaults(result), **values}
    )


async def test_ac1_page_shows_both_selectors_with_stored_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _form(hass, setup_integration, **_opts(setup_integration))
    for key, stored in (
        (CONF_BOILER_ENERGY_ENTITY, E_BOILER),
        (CONF_BOILER_POWER_ENTITY, P_BOILER),
    ):
        assert _field(result, key).description["suggested_value"] == stored
    _serialise(result)


async def test_ac1_selectors_filter_on_energy_and_power_device_class(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    schema = result["data_schema"].schema
    energy = schema[_field(result, CONF_BOILER_ENERGY_ENTITY)]
    power = schema[_field(result, CONF_BOILER_POWER_ENTITY)]
    assert energy.config["device_class"] == ["energy"]
    assert power.config["device_class"] == ["power"]
    assert energy.config["domain"] == ["sensor"]
    assert power.config["domain"] == ["sensor"]


async def test_ac2_valid_pair_is_saved_and_nothing_else_changes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    on_page = set(_defaults(result))
    result = await _save_boiler(
        hass,
        result,
        **{CONF_BOILER_ENERGY_ENTITY: E_BOILER, CONF_BOILER_POWER_ENTITY: P_BOILER},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_BOILER_ENERGY_ENTITY] == E_BOILER
    assert after[CONF_BOILER_POWER_ENTITY] == P_BOILER
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert (
        changed
        <= {
            CONF_BOILER_ENERGY_ENTITY,
            CONF_BOILER_POWER_ENTITY,
            "value_origin",
        }
        | on_page
    )


_ROLES = {
    CONF_DEVICE_ROLES: {E_AIRCO: "airco", E_BOILER: "boiler"},
    CONF_DEVICE_POWER_ENTITIES: {E_AIRCO: P_AIRCO},
}
_CASES = {
    "boiler_power_equals_other_role_power": (CONF_BOILER_POWER_ENTITY, P_AIRCO, _ROLES),
    "boiler_power_equals_house_load": (
        CONF_BOILER_POWER_ENTITY,
        SHARED,
        {CONF_HOUSE_LOAD_ENTITY: SHARED},
    ),
    "boiler_power_equals_grid": (
        CONF_BOILER_POWER_ENTITY,
        SHARED,
        {CONF_GRID_POWER_ENTITY: SHARED},
    ),
    "boiler_power_equals_pv": (
        CONF_BOILER_POWER_ENTITY,
        SHARED,
        {CONF_PV_POWER_ENTITY: SHARED},
    ),
    "boiler_power_equals_battery": (
        CONF_BOILER_POWER_ENTITY,
        SHARED,
        {CONF_BATTERY_POWER_ENTITY: SHARED},
    ),
    "boiler_power_equals_ev": (
        CONF_BOILER_POWER_ENTITY,
        SHARED,
        {CONF_EV_POWER_ENTITY: SHARED},
    ),
    "boiler_energy_has_other_role": (CONF_BOILER_ENERGY_ENTITY, E_AIRCO, _ROLES),
}


@pytest.mark.parametrize("code", sorted(_CASES))
async def test_ac2_double_counting_case_shows_its_error_and_stores_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry, code: str
) -> None:
    field, value, extra = _CASES[code]
    result = await _form(
        hass, setup_integration, **{**setup_integration.options, **extra}
    )
    stored = dict(setup_integration.options)
    result = await _save_boiler(hass, result, **{field: value})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: code}
    assert dict(setup_integration.options) == stored


async def test_ac2_counter_as_power_sensor_shows_its_error_and_stores_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    counter = "sensor.syn_counter_kwh"
    hass.states.async_set(counter, "5", {"unit_of_measurement": "kWh"})
    result = await _control(hass, setup_integration.entry_id)
    stored = dict(setup_integration.options)
    result = await _save_boiler(hass, result, **{CONF_BOILER_POWER_ENTITY: counter})
    assert result["errors"] == {
        CONF_BOILER_POWER_ENTITY: "boiler_power_not_power_sensor"
    }
    assert dict(setup_integration.options) == stored


async def test_ac3_clearing_a_selector_removes_the_key_and_the_entry_loads(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _form(hass, setup_integration, **_opts(setup_integration))
    result = await _save_boiler(
        hass, result, **{"clear_" + CONF_BOILER_POWER_ENTITY: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_BOILER_POWER_ENTITY not in setup_integration.options
    assert setup_integration.options[CONF_BOILER_ENERGY_ENTITY] == E_BOILER
    await hass.async_block_till_done()
    assert setup_integration.state is ConfigEntryState.LOADED


async def test_ac3_clearing_the_energy_selector_removes_its_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _form(hass, setup_integration, **_opts(setup_integration))
    result = await _save_boiler(
        hass, result, **{"clear_" + CONF_BOILER_ENERGY_ENTITY: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_BOILER_ENERGY_ENTITY not in setup_integration.options
    assert setup_integration.options[CONF_BOILER_POWER_ENTITY] == P_BOILER


def _flat(tree: Any, prefix: str = "") -> set[str]:
    if not isinstance(tree, dict):
        return {prefix}
    return {k for key, sub in tree.items() for k in _flat(sub, f"{prefix}.{key}")}


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ac4_new_fields_notes_and_errors_exist_in_both_languages(lang: str) -> None:
    data = json.loads((_TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    step = data["options"]["step"]["boiler"]
    for key in (CONF_BOILER_ENERGY_ENTITY, CONF_BOILER_POWER_ENTITY):
        for section in ("data", "data_description"):
            assert step[section][key], (lang, section, key)
            assert step[section]["clear_" + key], (lang, section, key)
    assert "only read" in step["description"] or "alleen gelezen" in step["description"]
    codes = [
        getattr(boiler_sources, name)
        for name in dir(boiler_sources)
        if name.startswith("ERR_")
    ]
    assert len(codes) == 8
    for code in codes:
        assert data["options"]["error"][code], (lang, code)
    assert data["options"]["step"]["energy"]["description"].count("{origins}") == 1
    assert "Boiler" in data["options"]["step"]["energy"]["description"]


def test_ac4_en_and_nl_have_the_same_boiler_and_error_keys() -> None:
    trees = [
        json.loads((_TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "nl")
    ]
    assert _flat(trees[0]["options"]["step"]["boiler"]) == _flat(
        trees[1]["options"]["step"]["boiler"]
    )
    assert _flat(trees[0]["options"]["error"]) == _flat(trees[1]["options"]["error"])


async def test_ac5_saving_the_page_changes_no_other_option(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _form(
        hass, setup_integration, **{**setup_integration.options, **_ROLES}
    )
    before = dict(setup_integration.options)
    on_page = set(_defaults(result))
    result = await _save_boiler(hass, result, **{CONF_BOILER_POWER_ENTITY: P_BOILER})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_DEVICE_ROLES] == before[CONF_DEVICE_ROLES]
    assert after[CONF_DEVICE_POWER_ENTITIES] == before[CONF_DEVICE_POWER_ENTITIES]
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed <= {CONF_BOILER_POWER_ENTITY, "value_origin"} | on_page


async def _energy_save(
    hass: HomeAssistant, entry: MockConfigEntry, options: dict[str, Any]
) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.ems.forecast.energy_prefs import (
        DeviceConsumption,
        EnergyPrefsProposal,
    )

    hass.config_entries.async_update_entry(entry, options=options)
    proposal = EnergyPrefsProposal(
        devices=(
            DeviceConsumption(E_BOILER, stat_rate=P_BOILER, name="Boiler"),
            DeviceConsumption(E_AIRCO, name="Airco"),
        )
    )
    read = "custom_components.alpha_ems_manager.config_flow.async_read_energy_prefs"
    with patch(read, return_value=proposal):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "energy"}
        )
        return await hass.config_entries.options.async_configure(
            result["flow_id"], {"device_0": "base", "device_1": "airco"}
        )


async def test_ac5_energy_page_does_not_write_the_boiler_row_when_keys_exist(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    options = _opts(
        setup_integration,
        **{CONF_DEVICE_ROLES: {E_BOILER: "boiler"}, CONF_DEVICE_POWER_ENTITIES: {}},
    )
    result = await _energy_save(hass, setup_integration, options)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved = setup_integration.options
    assert saved[CONF_DEVICE_ROLES][E_BOILER] == "boiler"
    assert E_BOILER not in saved[CONF_DEVICE_POWER_ENTITIES]
    # Other rows are still written.
    assert saved[CONF_DEVICE_ROLES][E_AIRCO] == "airco"


async def test_ac5_energy_page_still_writes_the_boiler_row_without_the_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k not in (CONF_BOILER_ENERGY_ENTITY, CONF_BOILER_POWER_ENTITY)
    }
    options[CONF_DEVICE_ROLES] = {E_BOILER: "boiler"}
    hass.states.async_set(
        P_BOILER, "500", {"unit_of_measurement": "W", "device_class": "power"}
    )
    result = await _energy_save(hass, setup_integration, options)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved = setup_integration.options
    assert saved[CONF_DEVICE_ROLES][E_BOILER] == "base"
    assert saved[CONF_DEVICE_POWER_ENTITIES][E_BOILER] == P_BOILER


def test_ac6_boiler_steering_stays_shadow_only() -> None:
    # The page only reads the sensors: no write permission key is on it.
    from custom_components.alpha_ems_manager import config_flow

    assert not [k for k in config_flow._BOILER_PAGE_KEYS if k.startswith("permit_")]


# --- boiler comfort temperature (shadow option) ---------------------------

from homeassistant.helpers.json import json_dumps  # noqa: E402

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_BOILER_COMFORT_C,
)


def _form_defaults(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }


def _frontend_serialise(result: dict[str, Any]) -> None:
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )


async def test_comfort_field_has_a_derived_default(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    options = {
        k: v for k, v in setup_integration.options.items() if k != CONF_BOILER_COMFORT_C
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _control(hass, setup_integration.entry_id)
    defaults = _form_defaults(result)
    assert defaults[CONF_BOILER_COMFORT_C] == (45 + 60) / 2
    # Display only: the stored options still lack the key.
    assert CONF_BOILER_COMFORT_C not in setup_integration.options


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("absent", 52.5),
        (None, 52.5),
        (30, 45),  # stale below the band: clamped for display
        (80, 60),  # stale above the band
        (50, 50),
    ],
)
async def test_comfort_form_serialises_and_submits_defaults(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    stored: Any,
    expected: float,
) -> None:
    options = {
        k: v for k, v in setup_integration.options.items() if k != CONF_BOILER_COMFORT_C
    }
    if stored != "absent":
        options[CONF_BOILER_COMFORT_C] = stored
    hass.config_entries.async_update_entry(setup_integration, options=options)
    result = await _control(hass, setup_integration.entry_id)
    _frontend_serialise(result)
    defaults = _form_defaults(result)
    assert defaults[CONF_BOILER_COMFORT_C] == expected
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BOILER_COMFORT_C] == expected


@pytest.mark.parametrize("comfort", [44, 61])
async def test_comfort_outside_band_is_rejected_and_not_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry, comfort: float
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **_form_defaults(result),
            CONF_BOILER_T_MIN_C: 45,
            CONF_BOILER_T_MAX_C: 60,
            CONF_BOILER_COMFORT_C: comfort,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_comfort_out_of_range"}
    _frontend_serialise(result)
    assert dict(setup_integration.options) == before


async def test_comfort_at_the_band_edges_is_accepted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for comfort in (45, 60):
        result = await _control(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                **_form_defaults(result),
                CONF_BOILER_T_MIN_C: 45,
                CONF_BOILER_T_MAX_C: 60,
                CONF_BOILER_COMFORT_C: comfort,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options[CONF_BOILER_COMFORT_C] == comfort


async def test_boiler_submit_does_not_freeze_unrelated_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """ffa75d4f: a boiler-only submit adds no option outside the boiler page."""
    before = set(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    on_page = set(_form_defaults(result))
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _form_defaults(result)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    added = set(setup_integration.options) - before
    assert added <= on_page | {"value_origin"}
    for unrelated in (
        "quarter_handover_continues",
        "serialize_control_writes",
        "regret_issued_min_coverage",
        "hold_value_cumulative",
    ):
        assert unrelated not in setup_integration.options or unrelated in before
