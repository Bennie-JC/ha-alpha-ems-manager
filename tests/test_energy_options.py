"""Energy options page: device roles and optional source prefill."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_POWER_ENTITY,
    CONF_DEVICE_POWER_ENTITIES,
    CONF_DEVICE_ROLES,
    CONF_DEVICE_ROLES_CONFIRMED,
    CONF_ENERGY_PREFILL_SOURCES,
    CONF_GRID_POWER_ENTITY,
    CONF_PV_POWER_ENTITY,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    AreaSnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
)
from custom_components.alpha_ems_manager.ems.forecast.energy_prefs import (
    DeviceConsumption,
    EnergyFlowMapping,
    EnergyPrefsProposal,
)

READ = "custom_components.alpha_ems_manager.config_flow.async_read_energy_prefs"

PROPOSAL = EnergyPrefsProposal(
    grid_import=EnergyFlowMapping("sensor.grid_kwh", "sensor.dash_grid_w"),
    pv=EnergyFlowMapping("sensor.pv_kwh", "sensor.dash_pv_w"),
    battery_discharge=EnergyFlowMapping("sensor.bat_kwh", "sensor.dash_bat_w"),
    devices=(
        DeviceConsumption("sensor.a_kwh", name="A"),
        DeviceConsumption("sensor.b_kwh"),
        DeviceConsumption("sensor.c_kwh", name="C"),
    ),
)


async def open_energy(
    hass: HomeAssistant, entry: MockConfigEntry, proposal: Any
) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    assert "energy" in result["menu_options"]
    with patch(READ, return_value=proposal):
        return await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "energy"}
        )


async def save(
    hass: HomeAssistant, form: dict[str, Any], proposal: Any, data: dict[str, Any]
) -> dict[str, Any]:
    with patch(READ, return_value=proposal):
        return await hass.config_entries.options.async_configure(form["flow_id"], data)


def keys(form: dict[str, Any]) -> list[str]:
    return [str(k) for k in form["data_schema"].schema]


async def test_no_energy_config_shows_form_and_saves_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    form = await open_energy(hass, setup_integration, None)
    assert form["type"] is FlowResultType.FORM
    assert keys(form) == [CONF_ENERGY_PREFILL_SOURCES]
    result = await save(hass, form, None, {CONF_ENERGY_PREFILL_SOURCES: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(setup_integration.options) == before
    assert CONF_DEVICE_ROLES not in setup_integration.options


async def test_three_devices_three_selectors_and_roles_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    form = await open_energy(hass, setup_integration, PROPOSAL)
    assert keys(form) == [
        CONF_ENERGY_PREFILL_SOURCES,
        "device_0",
        "device_1",
        "device_2",
    ]
    before = dict(setup_integration.options)
    result = await save(hass, form, PROPOSAL, {"device_0": "airco", "device_2": "ev"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts[CONF_DEVICE_ROLES]["sensor.a_kwh"] == "airco"
    assert opts[CONF_DEVICE_ROLES]["sensor.c_kwh"] == "ev"
    assert opts[CONF_DEVICE_ROLES]["sensor.b_kwh"] == "base"
    for key, value in before.items():
        if key not in (CONF_DEVICE_ROLES, "value_origin"):
            assert opts[key] == value


async def test_prefill_off_leaves_sources_untouched(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_PV_POWER_ENTITY: ""},
    )
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {CONF_ENERGY_PREFILL_SOURCES: False})
    assert setup_integration.options[CONF_PV_POWER_ENTITY] == ""
    assert CONF_BATTERY_POWER_ENTITY not in setup_integration.options or (
        setup_integration.options[CONF_BATTERY_POWER_ENTITY] != "sensor.dash_bat_w"
    )


async def test_prefill_on_fills_only_empty_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    existing = setup_integration.data.get(CONF_GRID_POWER_ENTITY) or "sensor.mine"
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_GRID_POWER_ENTITY: existing,
            CONF_PV_POWER_ENTITY: "",
            CONF_BATTERY_POWER_ENTITY: "",
        },
        data={
            k: v
            for k, v in setup_integration.data.items()
            if k not in (CONF_PV_POWER_ENTITY, CONF_BATTERY_POWER_ENTITY)
        },
    )
    for entity_id in ("sensor.dash_pv_w", "sensor.dash_bat_w"):
        hass.states.async_set(entity_id, "10", {"unit_of_measurement": "W"})
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {CONF_ENERGY_PREFILL_SOURCES: True})
    opts = setup_integration.options
    assert opts[CONF_GRID_POWER_ENTITY] == existing
    assert opts[CONF_PV_POWER_ENTITY] == "sensor.dash_pv_w"
    assert opts[CONF_BATTERY_POWER_ENTITY] == "sensor.dash_bat_w"
    assert opts[CONF_ENERGY_PREFILL_SOURCES] is True


async def test_unknown_stored_role_is_kept_and_shown_as_ignore(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_DEVICE_ROLES: {"sensor.a_kwh": "mystery", "sensor.gone": "ev"},
        },
    )
    form = await open_energy(hass, setup_integration, PROPOSAL)
    defaults = {
        str(k): k.default()
        for k in form["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["device_0"] == "ignore"
    assert defaults["device_1"] == "base"
    await save(hass, form, PROPOSAL, {})
    roles = setup_integration.options[CONF_DEVICE_ROLES]
    assert roles["sensor.gone"] == "ev"


async def test_prefill_skips_non_power_entities(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_PV_POWER_ENTITY: "",
            CONF_BATTERY_POWER_ENTITY: "",
        },
        data={
            k: v
            for k, v in setup_integration.data.items()
            if k not in (CONF_PV_POWER_ENTITY, CONF_BATTERY_POWER_ENTITY)
        },
    )
    hass.states.async_set(
        "sensor.dash_pv_w",
        "1.0",
        {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
    )
    hass.states.async_set(
        "sensor.dash_bat_w",
        "5",
        {"unit_of_measurement": "W", "state_class": "total"},
    )
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {CONF_ENERGY_PREFILL_SOURCES: True})
    opts = setup_integration.options
    assert not opts.get(CONF_PV_POWER_ENTITY)
    assert not opts.get(CONF_BATTERY_POWER_ENTITY)


async def test_device_power_entities_are_stored_from_stat_rate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    proposal = EnergyPrefsProposal(
        devices=(
            DeviceConsumption("sensor.a_kwh", "sensor.a_w", "A"),
            DeviceConsumption("sensor.b_kwh", "sensor.b_counter"),
            DeviceConsumption("sensor.c_kwh"),
        )
    )
    hass.states.async_set("sensor.a_w", "50", {"unit_of_measurement": "W"})
    hass.states.async_set(
        "sensor.b_counter",
        "3",
        {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
    )
    form = await open_energy(hass, setup_integration, proposal)
    await save(hass, form, proposal, {"device_0": "airco"})
    stored = setup_integration.options[CONF_DEVICE_POWER_ENTITIES]
    assert stored == {"sensor.a_kwh": "sensor.a_w"}
    assert CONF_DEVICE_POWER_ENTITIES not in keys(form)


SNAP = "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot"


def _three_devices() -> EnergyPrefsProposal:
    return EnergyPrefsProposal(
        devices=(
            DeviceConsumption("sensor.a_kwh", name="Prefs A"),
            DeviceConsumption("sensor.b_kwh"),
            DeviceConsumption("sensor.c_kwh", name="Prefs C"),
        )
    )


async def test_description_lists_real_names_and_areas_in_field_order(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    snapshot = RegistrySnapshot(
        areas=(AreaSnap("kitchen", "Kitchen"), AreaSnap("garage", "Garage")),
        devices=(
            DeviceSnap("dev_a", name="Dishwasher", area_id="kitchen"),
            DeviceSnap("dev_c", name="Heat pump", area_id="garage"),
        ),
        entities=(
            EntitySnap("sensor.a_kwh", device_id="dev_a"),
            EntitySnap("sensor.b_kwh", area_id="kitchen"),
            EntitySnap("sensor.c_kwh", device_id="dev_c"),
        ),
    )
    hass.states.async_set("sensor.b_kwh", "1", {"friendly_name": "Fridge"})
    proposal = _three_devices()
    with patch(SNAP, return_value=snapshot):
        form = await open_energy(hass, setup_integration, proposal)
    assert keys(form) == [
        CONF_ENERGY_PREFILL_SOURCES,
        "device_0",
        "device_1",
        "device_2",
    ]
    text = form["description_placeholders"]["devices"]
    assert text.splitlines() == [
        "1. Dishwasher (Kitchen)",
        "2. Fridge (Kitchen)",
        "3. Heat pump (Garage)",
    ]
    assert "device_" not in text
    result = await save(hass, form, proposal, {"device_1": "airco"})
    assert setup_integration.options[CONF_DEVICE_ROLES]["sensor.b_kwh"] == "airco"
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_empty_snapshot_falls_back_prefs_then_friendly_then_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.states.async_set("sensor.b_kwh", "1", {"friendly_name": "Fridge"})
    with patch(SNAP, return_value=RegistrySnapshot()):
        form = await open_energy(hass, setup_integration, _three_devices())
    assert form["description_placeholders"]["devices"].splitlines() == [
        "1. Prefs A",
        "2. Fridge",
        "3. Prefs C",
    ]
    hass.states.async_remove("sensor.b_kwh")
    with patch(SNAP, return_value=RegistrySnapshot()):
        form = await open_energy(hass, setup_integration, _three_devices())
    assert form["description_placeholders"]["devices"].splitlines()[1] == (
        "2. sensor.b_kwh"
    )


async def test_snapshot_failure_still_renders_the_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    with patch(SNAP, side_effect=RuntimeError("boom")):
        form = await open_energy(hass, setup_integration, _three_devices())
    assert form["type"] is FlowResultType.FORM
    assert form["description_placeholders"]["devices"].splitlines()[0] == ("1. Prefs A")


async def test_stored_roles_of_removed_devices_survive(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_DEVICE_ROLES: {"sensor.gone_kwh": "airco"},
        },
    )
    proposal = _three_devices()
    form = await open_energy(hass, setup_integration, proposal)
    await save(hass, form, proposal, {"device_0": "airco"})
    roles = setup_integration.options[CONF_DEVICE_ROLES]
    assert roles["sensor.gone_kwh"] == "airco"
    assert roles["sensor.a_kwh"] == "airco"


def _set_options(hass: HomeAssistant, entry: MockConfigEntry, **extra: Any) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **extra})


async def test_save_unchanged_adds_nothing_to_marker(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {})
    assert CONF_DEVICE_ROLES_CONFIRMED not in setup_integration.options


async def test_changed_role_is_added_to_marker(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {"device_0": "airco"})
    assert setup_integration.options[CONF_DEVICE_ROLES_CONFIRMED] == ["sensor.a_kwh"]
    # Saving the same values again keeps the marker as it is.
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {"device_0": "airco"})
    assert setup_integration.options[CONF_DEVICE_ROLES_CONFIRMED] == ["sensor.a_kwh"]


async def test_role_reverted_to_base_is_confirmed(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _set_options(
        hass,
        setup_integration,
        **{
            CONF_DEVICE_ROLES: {"sensor.a_kwh": "airco"},
            CONF_DEVICE_ROLES_CONFIRMED: ["sensor.a_kwh"],
        },
    )
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {"device_0": "base"})
    opts = setup_integration.options
    assert opts[CONF_DEVICE_ROLES]["sensor.a_kwh"] == "base"
    assert opts[CONF_DEVICE_ROLES_CONFIRMED] == ["sensor.a_kwh"]


async def test_first_marker_write_is_seeded_from_stored_roles(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _set_options(
        hass, setup_integration, **{CONF_DEVICE_ROLES: {"sensor.a_kwh": "boiler"}}
    )
    assert CONF_DEVICE_ROLES_CONFIRMED not in setup_integration.options
    form = await open_energy(hass, setup_integration, PROPOSAL)
    await save(hass, form, PROPOSAL, {"device_2": "ev"})
    assert setup_integration.options[CONF_DEVICE_ROLES_CONFIRMED] == [
        "sensor.a_kwh",
        "sensor.c_kwh",
    ]


async def test_fix_flow_choice_is_read_back_by_the_energy_step(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.repairs import DeviceFunctionRepairFlow

    for stat_id, role in (("sensor.a_kwh", "deferrable"), ("sensor.c_kwh", "airco")):
        flow = DeviceFunctionRepairFlow(
            {"entry_id": setup_integration.entry_id, "stat_id": stat_id}
        )
        flow.hass = hass
        # The init step only opens the form; the choice is submitted on confirm (#2055).
        await flow.async_step_confirm({"role": role})
    form = await open_energy(hass, setup_integration, PROPOSAL)
    defaults = {str(k): k.default() for k in form["data_schema"].schema}
    assert defaults["device_0"] == "deferrable"
    assert defaults["device_2"] == "airco"
    await save(hass, form, PROPOSAL, {})
    roles = setup_integration.options[CONF_DEVICE_ROLES]
    assert roles["sensor.a_kwh"] == "deferrable"
    assert roles["sensor.c_kwh"] == "airco"
