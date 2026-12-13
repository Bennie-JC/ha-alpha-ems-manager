"""The config and options flows.

The flow's job is to stop a bad selection from ever reaching the learning
pipeline. Most of these tests are therefore about rejection: wrong unit, wrong
device class, missing entity, non-numeric state.
"""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_FRANK_ENTRY_ID,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HAS_PV,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_NAME,
    CONF_PV_POWER_ENTITY,
    CONF_SOLCAST_ENTRY_ID,
    CONF_USE_PV_FORECAST,
    DEFAULT_BATTERY_MIN_SOC_PERCENT,
    DEFAULT_BATTERY_POWER_SIGN,
    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    DEFAULT_GRID_POWER_SIGN,
    DOMAIN,
    SIGN_BATTERY_POSITIVE_IS_CHARGE,
    SIGN_GRID_NEGATIVE_IS_IMPORT,
)

from .conftest import (
    BATTERY_POWER,
    BATTERY_SOC,
    DAILY_HOUSE_LOAD,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
    set_sensor,
)
from .insight_entities import INSIGHT_ENTITIES, LEGACY_ENTITY_COUNT

# An alternative grid meter, to prove HomeWizard is not special-cased.
DSMR_GRID = "sensor.dsmr_power_delivered"


def user_step(**overrides: Any) -> dict[str, Any]:
    """Return a valid first-step payload."""
    return {
        CONF_NAME: "Alpha EMS",
        CONF_HOUSE_LOAD_ENTITY: HOUSE_LOAD,
        CONF_DAILY_HOUSE_LOAD_ENTITY: DAILY_HOUSE_LOAD,
        CONF_HAS_PV: True,
        CONF_USE_PV_FORECAST: False,
        **overrides,
    }


#: A plausible 10 kWh battery with a 5 kW inverter, used wherever a test needs
#: the Phase-3 planning figures to be present and does not care what they are.
BATTERY_PLANNING = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT: (
        DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT
    ),
}


def battery_step(**overrides: Any) -> dict[str, Any]:
    """Return a valid battery-step payload, sources and planning figures alike."""
    return {
        CONF_BATTERY_SOC_ENTITY: BATTERY_SOC,
        CONF_BATTERY_POWER_ENTITY: BATTERY_POWER,
        CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
        **BATTERY_PLANNING,
        **overrides,
    }


def battery_options_payload(**overrides: Any) -> dict[str, Any]:
    """Return a valid submission for the battery-planning options page."""
    return {**BATTERY_PLANNING, **overrides}


def grid_step(**overrides: Any) -> dict[str, Any]:
    """Return a valid grid-step payload."""
    return {
        CONF_GRID_POWER_ENTITY: GRID_POWER,
        CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
        **overrides,
    }


async def start(hass: HomeAssistant) -> dict[str, Any]:
    """Begin the classic user flow (welcome, then the manual identity step)."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "welcome"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"classic_setup": True}
    )


async def submit(hass: HomeAssistant, flow_id: str, payload: dict) -> dict[str, Any]:
    """Submit one step."""
    return await hass.config_entries.flow.async_configure(flow_id, payload)


async def open_options(
    hass: HomeAssistant, entry_id: str, page: str = "grid"
) -> dict[str, Any]:
    """Open one page of the options flow.

    The options flow is a menu since Phase 3 added the battery-planning figures:
    thirteen source selections and five hardware numbers are edited on different
    occasions, and appending the numbers to the existing form would have buried
    them. Every options test goes through here so the navigation lives in one
    place.
    """
    result = await hass.config_entries.options.async_init(entry_id)
    if result["type"] is FlowResultType.MENU:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
    return result


#: Source keys of each options page that replaced the single ``sources`` page.
SOURCE_PAGES: dict[str, tuple[str, ...]] = {
    "grid": (
        CONF_HOUSE_LOAD_ENTITY,
        CONF_DAILY_HOUSE_LOAD_ENTITY,
        CONF_GRID_POWER_ENTITY,
        CONF_GRID_POWER_SIGN,
        CONF_GRID_EXPORT_ENERGY_ENTITY,
        CONF_FRANK_ENTRY_ID,
    ),
    "solar": (
        CONF_HAS_PV,
        CONF_PV_POWER_ENTITY,
        CONF_USE_PV_FORECAST,
        CONF_SOLCAST_ENTRY_ID,
    ),
    "battery": (
        CONF_BATTERY_SOC_ENTITY,
        CONF_BATTERY_POWER_ENTITY,
        CONF_BATTERY_POWER_SIGN,
    ),
}


async def submit_sources(
    hass: HomeAssistant, entry_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Submit a legacy all-in-one sources payload page by page.

    Each category page gets the keys it owns. The first result that is not a
    saved entry is returned (so a validation error surfaces); else the last.
    """
    result: dict[str, Any] = {}
    for page, keys in SOURCE_PAGES.items():
        result = await open_options(hass, entry_id, page)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {k: v for k, v in payload.items() if k in keys}
        )
        if result["type"] is not FlowResultType.CREATE_ENTRY:
            return result
    return result


# -- happy paths -------------------------------------------------------------


async def test_a_complete_setup_creates_the_entry(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """The full five-step flow produces a config entry with every selection."""
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "identity"

    result = await submit(hass, result["flow_id"], user_step())
    assert result["step_id"] == "battery"

    result = await submit(hass, result["flow_id"], battery_step())
    assert result["step_id"] == "solar"

    result = await submit(hass, result["flow_id"], {CONF_PV_POWER_ENTITY: PV_POWER})
    assert result["step_id"] == "grid"

    result = await submit(hass, result["flow_id"], grid_step())
    assert result["step_id"] == "sources"

    result = await submit(
        hass, result["flow_id"], {CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Alpha EMS"
    data = result["data"]
    assert data[CONF_HOUSE_LOAD_ENTITY] == HOUSE_LOAD
    assert data[CONF_PV_POWER_ENTITY] == PV_POWER
    assert data[CONF_GRID_POWER_ENTITY] == GRID_POWER
    assert data[CONF_FRANK_ENTRY_ID] == frank_config_entry.entry_id
    assert data[CONF_BATTERY_POWER_SIGN] == DEFAULT_BATTERY_POWER_SIGN


async def test_without_pv_the_solar_step_is_skipped(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """A PV-less system is never asked where its panels are."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    assert result["step_id"] == "battery"

    result = await submit(hass, result["flow_id"], battery_step())
    assert result["step_id"] == "grid", "solar step should have been skipped"

    result = await submit(hass, result["flow_id"], grid_step())
    result = await submit(
        hass, result["flow_id"], {CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_PV_POWER_ENTITY not in result["data"]


async def test_pv_forecast_requires_and_records_solcast(
    hass: HomeAssistant,
    source_entities: None,
    frank_config_entry: MockConfigEntry,
    solcast_config_entry: MockConfigEntry,
) -> None:
    """Enabling the forecast adds a Solcast selection to the last step."""
    result = await start(hass)
    result = await submit(
        hass, result["flow_id"], user_step(**{CONF_USE_PV_FORECAST: True})
    )
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(hass, result["flow_id"], {CONF_PV_POWER_ENTITY: PV_POWER})
    result = await submit(hass, result["flow_id"], grid_step())
    assert result["step_id"] == "sources"

    result = await submit(
        hass,
        result["flow_id"],
        {
            CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id,
            CONF_SOLCAST_ENTRY_ID: solcast_config_entry.entry_id,
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SOLCAST_ENTRY_ID] == solcast_config_entry.entry_id


async def test_an_alternative_grid_meter_is_accepted(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """A DSMR sensor works exactly as well as a HomeWizard one.

    Nothing in the flow special-cases a meter integration; only the unit is
    checked.
    """
    set_sensor(hass, DSMR_GRID, 1.234, "kW", "power")

    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(
        hass,
        result["flow_id"],
        grid_step(**{CONF_GRID_POWER_ENTITY: DSMR_GRID}),
    )
    result = await submit(
        hass, result["flow_id"], {CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_GRID_POWER_ENTITY] == DSMR_GRID


async def test_both_sign_conventions_can_be_chosen(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Neither sign convention is hard-coded."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    result = await submit(
        hass,
        result["flow_id"],
        battery_step(**{CONF_BATTERY_POWER_SIGN: SIGN_BATTERY_POSITIVE_IS_CHARGE}),
    )
    result = await submit(
        hass,
        result["flow_id"],
        grid_step(**{CONF_GRID_POWER_SIGN: SIGN_GRID_NEGATIVE_IS_IMPORT}),
    )
    result = await submit(
        hass, result["flow_id"], {CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id}
    )

    assert result["data"][CONF_BATTERY_POWER_SIGN] == SIGN_BATTERY_POSITIVE_IS_CHARGE
    assert result["data"][CONF_GRID_POWER_SIGN] == SIGN_GRID_NEGATIVE_IS_IMPORT


# -- missing prerequisites ---------------------------------------------------


async def test_without_frank_the_flow_continues_and_creates_the_entry(
    hass: HomeAssistant, source_entities: None
) -> None:
    """No FQP instance installed: setup still completes, with no Frank id stored."""
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(hass, result["flow_id"], grid_step())

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_FRANK_ENTRY_ID not in result["data"]


async def test_with_frank_the_field_is_offered_and_optional(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """An installed FQP entry is offered in the sources step but may be skipped."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(hass, result["flow_id"], grid_step())

    assert result["step_id"] == "sources"
    markers = {str(marker): marker for marker in result["data_schema"].schema}
    assert isinstance(markers[CONF_FRANK_ENTRY_ID], vol.Optional)

    result = await submit(hass, result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_FRANK_ENTRY_ID not in result["data"]


async def test_pv_forecast_without_solcast_is_reported_inline(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Asking for a forecast with no Solcast is a field error, not an abort.

    An abort would discard everything the user had already typed, when simply
    turning the toggle off is a perfectly good way forward.
    """
    result = await start(hass)
    result = await submit(
        hass, result["flow_id"], user_step(**{CONF_USE_PV_FORECAST: True})
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "identity"
    assert result["errors"] == {CONF_USE_PV_FORECAST: "solcast_not_configured"}


async def test_pv_disabled_without_solcast_is_fine(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Solcast is only required when the forecast is actually wanted."""
    result = await start(hass)
    result = await submit(
        hass, result["flow_id"], user_step(**{CONF_USE_PV_FORECAST: False})
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "battery"


# -- validation --------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "unit", "device_class", "expected"),
    [
        (100, "kWh", "energy", "invalid_power_entity"),
        (100, "%", "battery", "invalid_power_entity"),
        (100, None, None, "invalid_power_entity"),
        (21.5, "°C", "temperature", "invalid_power_entity"),
        ("closed", "W", "power", "entity_not_numeric"),
    ],
)
async def test_an_incompatible_house_load_entity_is_rejected(
    hass: HomeAssistant,
    source_entities: None,
    frank_config_entry: MockConfigEntry,
    state,
    unit,
    device_class,
    expected,
) -> None:
    """The learning source must be a numeric power sensor."""
    bad = "sensor.wrong_kind_of_thing"
    set_sensor(hass, bad, state, unit, device_class)

    result = await start(hass)
    result = await submit(
        hass, result["flow_id"], user_step(**{CONF_HOUSE_LOAD_ENTITY: bad})
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_HOUSE_LOAD_ENTITY: expected}


async def test_a_missing_house_load_entity_is_rejected(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """An entity that does not exist cannot be the learning source."""
    result = await start(hass)
    result = await submit(
        hass,
        result["flow_id"],
        user_step(**{CONF_HOUSE_LOAD_ENTITY: "sensor.does_not_exist"}),
    )

    assert result["errors"] == {CONF_HOUSE_LOAD_ENTITY: "entity_not_found"}


async def test_an_unavailable_source_is_still_accepted(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """A momentarily unavailable sensor does not block setup.

    Cloud-backed integrations drop out regularly; refusing the selection would
    be far more annoying than useful, and the unit is still readable.
    """
    flaky = "sensor.flaky_power"
    set_sensor(hass, flaky, "unavailable", "W", "power")

    result = await start(hass)
    result = await submit(
        hass, result["flow_id"], user_step(**{CONF_HOUSE_LOAD_ENTITY: flaky})
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "battery"


async def test_a_non_percentage_battery_soc_is_rejected(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """State of charge must be a percentage."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step())
    result = await submit(
        hass,
        result["flow_id"],
        battery_step(**{CONF_BATTERY_SOC_ENTITY: BATTERY_POWER}),
    )

    assert result["errors"] == {CONF_BATTERY_SOC_ENTITY: "invalid_percentage_entity"}


async def test_a_non_energy_validation_sensor_is_rejected(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """The optional daily cross-check must be an energy sensor."""
    result = await start(hass)
    result = await submit(
        hass,
        result["flow_id"],
        user_step(**{CONF_DAILY_HOUSE_LOAD_ENTITY: HOUSE_LOAD}),
    )

    assert result["errors"] == {CONF_DAILY_HOUSE_LOAD_ENTITY: "invalid_energy_entity"}


async def test_the_validation_sensor_is_optional(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Omitting the daily cross-check is allowed."""
    payload = user_step()
    payload.pop(CONF_DAILY_HOUSE_LOAD_ENTITY)

    result = await start(hass)
    result = await submit(hass, result["flow_id"], payload)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "battery"


async def test_a_bad_pv_entity_is_rejected(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """The PV step validates just as strictly as the others."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step())
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(
        hass, result["flow_id"], {CONF_PV_POWER_ENTITY: DAILY_HOUSE_LOAD}
    )

    assert result["errors"] == {CONF_PV_POWER_ENTITY: "invalid_power_entity"}


async def test_a_bad_grid_entity_is_rejected(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """The grid step validates the unit too."""
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step(**{CONF_HAS_PV: False}))
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(
        hass, result["flow_id"], grid_step(**{CONF_GRID_POWER_ENTITY: BATTERY_SOC})
    )

    assert result["errors"] == {CONF_GRID_POWER_ENTITY: "invalid_power_entity"}


async def test_recovering_from_an_error_continues_the_flow(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Correcting a rejected field lets the flow proceed normally."""
    result = await start(hass)
    result = await submit(
        hass,
        result["flow_id"],
        user_step(**{CONF_HOUSE_LOAD_ENTITY: "sensor.does_not_exist"}),
    )
    assert result["errors"]

    result = await submit(hass, result["flow_id"], user_step())
    assert result["step_id"] == "battery"
    assert not result.get("errors")


# -- multiple instances ------------------------------------------------------


async def test_a_second_instance_can_be_added(
    hass: HomeAssistant, source_entities: None, frank_config_entry: MockConfigEntry
) -> None:
    """Two houses, two entries. Nothing aborts as already-configured."""
    for name in ("Alpha EMS", "Alpha EMS Cottage"):
        result = await start(hass)
        result = await submit(
            hass,
            result["flow_id"],
            user_step(**{CONF_NAME: name, CONF_HAS_PV: False}),
        )
        result = await submit(hass, result["flow_id"], battery_step())
        result = await submit(hass, result["flow_id"], grid_step())
        result = await submit(
            hass, result["flow_id"], {CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == name

    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


# -- options flow ------------------------------------------------------------


def options_payload(frank_entry_id: str, **overrides: Any) -> dict[str, Any]:
    """Return a valid options submission."""
    return {
        CONF_HOUSE_LOAD_ENTITY: HOUSE_LOAD,
        CONF_DAILY_HOUSE_LOAD_ENTITY: DAILY_HOUSE_LOAD,
        CONF_BATTERY_SOC_ENTITY: BATTERY_SOC,
        CONF_BATTERY_POWER_ENTITY: BATTERY_POWER,
        CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
        CONF_HAS_PV: True,
        CONF_PV_POWER_ENTITY: PV_POWER,
        CONF_GRID_POWER_ENTITY: GRID_POWER,
        CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
        CONF_FRANK_ENTRY_ID: frank_entry_id,
        CONF_USE_PV_FORECAST: False,
        **overrides,
    }


def grid_page_payload(frank_entry_id: str, **overrides: Any) -> dict[str, Any]:
    """Return the part of a valid options submission that the grid page owns."""
    full = options_payload(frank_entry_id, **overrides)
    return {k: v for k, v in full.items() if k in SOURCE_PAGES["grid"]}


async def test_the_options_form_renders(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """Every changeable source appears on one page."""
    keys: set[str] = set()
    for page in ("grid", "solar", "battery"):
        result = await open_options(hass, setup_integration.entry_id, page)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == page
        keys |= {str(marker) for marker in result["data_schema"].schema}
    # The planning figures and the learned-efficiency override are not sources.
    keys -= set(BATTERY_PLANNING) | {
        CONF_BATTERY_EFFICIENCY_OVERRIDE,
        CONF_BOILER_KWH_DAY_OVERRIDE,
        CONF_EV_KWH_DAY_OVERRIDE,
    }
    # Every source listed in the README as changeable, plus the Solcast slot,
    # which is always rendered but only required when the forecast is enabled,
    # and the beta.48 export counter, which is rendered always and required never.
    assert keys == set(options_payload(frank_config_entry.entry_id)) | {
        CONF_SOLCAST_ENTRY_ID,
        CONF_GRID_EXPORT_ENERGY_ENTITY,
    }


async def test_changing_a_source_is_saved_and_reloads(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """A new house-load entity takes effect without re-adding the integration."""
    replacement = "sensor.new_house_load"
    set_sensor(hass, replacement, 1500, "W", "power")

    result = await submit_sources(
        hass,
        setup_integration.entry_id,
        options_payload(
            frank_config_entry.entry_id, **{CONF_HOUSE_LOAD_ENTITY: replacement}
        ),
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_HOUSE_LOAD_ENTITY] == replacement
    assert setup_integration.runtime_data.config.house_load_entity == replacement


async def test_unrelated_options_are_preserved(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """An edit never silently drops a key the form does not render.

    A future release adding an option must not have it wiped by a user changing
    something unrelated in an older form.
    """
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "future_option": "keep me"},
    )
    await hass.async_block_till_done()

    await submit_sources(
        hass,
        setup_integration.entry_id,
        options_payload(
            frank_config_entry.entry_id,
            **{CONF_BATTERY_POWER_SIGN: SIGN_BATTERY_POSITIVE_IS_CHARGE},
        ),
    )
    await hass.async_block_till_done()

    assert setup_integration.options["future_option"] == "keep me"
    assert (
        setup_integration.options[CONF_BATTERY_POWER_SIGN]
        == SIGN_BATTERY_POSITIVE_IS_CHARGE
    )


async def test_options_reject_an_incompatible_entity(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """The options form validates as strictly as the config flow."""
    result = await submit_sources(
        hass,
        setup_integration.entry_id,
        options_payload(
            frank_config_entry.entry_id, **{CONF_HOUSE_LOAD_ENTITY: DAILY_HOUSE_LOAD}
        ),
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_HOUSE_LOAD_ENTITY: "invalid_power_entity"}


async def test_declaring_pv_without_a_pv_entity_is_rejected(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """Consistency between the toggle and the entity is enforced."""
    payload = options_payload(frank_config_entry.entry_id, **{CONF_HAS_PV: True})
    payload.pop(CONF_PV_POWER_ENTITY)

    result = await submit_sources(hass, setup_integration.entry_id, payload)

    assert result["errors"] == {CONF_PV_POWER_ENTITY: "pv_entity_required"}


async def test_enabling_the_forecast_without_solcast_is_rejected(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """The same consistency rule applies to the PV forecast."""
    result = await submit_sources(
        hass,
        setup_integration.entry_id,
        options_payload(frank_config_entry.entry_id, **{CONF_USE_PV_FORECAST: True}),
    )

    assert result["errors"] == {CONF_SOLCAST_ENTRY_ID: "solcast_entry_required"}


async def test_clearing_the_optional_validation_sensor_removes_it(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """An optional field left blank is cleared, not silently retained."""
    payload = options_payload(frank_config_entry.entry_id)
    payload.pop(CONF_DAILY_HOUSE_LOAD_ENTITY)

    await submit_sources(hass, setup_integration.entry_id, payload)
    await hass.async_block_till_done()

    # Recorded as an explicit None rather than removed: the effective config
    # falls back to entry.data, so a missing key would restore the old value.
    assert setup_integration.options[CONF_DAILY_HOUSE_LOAD_ENTITY] is None
    assert setup_integration.runtime_data.config.daily_house_load_entity is None


async def test_reload_after_options_creates_no_duplicate_entities(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """Changing an option must not leave ``_2`` entities behind."""
    await submit_sources(
        hass,
        setup_integration.entry_id,
        options_payload(
            frank_config_entry.entry_id,
            **{CONF_GRID_POWER_SIGN: SIGN_GRID_NEGATIVE_IS_IMPORT},
        ),
    )
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    ours = [
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN
    ]
    assert set(ours) >= INSIGHT_ENTITIES
    assert len(ours) == LEGACY_ENTITY_COUNT + len(INSIGHT_ENTITIES)
    assert not [entity_id for entity_id in ours if entity_id.endswith("_2")]


async def test_control_step_offers_the_schedule_fields_and_keeps_other_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The schedule fields are optional, off by default, and saving keeps the rest."""
    from custom_components.alpha_ems_manager.const import (
        CONF_SCHEDULE_CHARGE_START,
        CONF_SCHEDULE_CHARGE_STOP,
        CONF_SCHEDULE_DISCHARGE_START,
        CONF_SCHEDULE_DISCHARGE_STOP,
        CONF_SCHEDULE_ENABLED,
    )

    before = dict(setup_integration.options)
    assert CONF_SCHEDULE_ENABLED not in before

    result = await open_options(hass, setup_integration.entry_id, "control")
    markers = {str(m): m for m in result["data_schema"].schema}
    for key in (
        CONF_SCHEDULE_CHARGE_START,
        CONF_SCHEDULE_CHARGE_STOP,
        CONF_SCHEDULE_DISCHARGE_START,
        CONF_SCHEDULE_DISCHARGE_STOP,
    ):
        assert isinstance(markers[key], vol.Optional)
    assert markers[CONF_SCHEDULE_ENABLED].default() is False

    form_defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **form_defaults,
            CONF_SCHEDULE_ENABLED: True,
            CONF_SCHEDULE_CHARGE_START: "input_datetime.test_charge_start",
            CONF_SCHEDULE_CHARGE_STOP: "input_datetime.test_charge_stop",
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = setup_integration.options
    assert options[CONF_SCHEDULE_ENABLED] is True
    assert options[CONF_SCHEDULE_CHARGE_START] == "input_datetime.test_charge_start"
    for key, old in before.items():
        assert options[key] == old


async def test_options_flow_max_export_kw_is_optional(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The export limit is offered without a default, saved, and clearable."""
    from custom_components.alpha_ems_manager.const import CONF_MAX_EXPORT_KW

    result = await open_options(hass, setup_integration.entry_id, "economics")
    markers = {str(m): m for m in result["data_schema"].schema}
    assert isinstance(markers[CONF_MAX_EXPORT_KW], vol.Optional)
    assert markers[CONF_MAX_EXPORT_KW].default is vol.UNDEFINED

    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, CONF_MAX_EXPORT_KW: 4.5}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_MAX_EXPORT_KW] == 4.5

    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(defaults)
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_MAX_EXPORT_KW not in setup_integration.options


async def test_options_without_frank_offer_no_field_and_save(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """With no FQP entry installed the sources page renders without the field."""
    await hass.config_entries.async_remove(frank_config_entry.entry_id)
    await hass.async_block_till_done()

    result = await open_options(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    keys = {str(marker) for marker in result["data_schema"].schema}
    assert CONF_FRANK_ENTRY_ID not in keys

    payload = grid_page_payload("unused")
    payload.pop(CONF_FRANK_ENTRY_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_options_with_a_stale_frank_id_still_save(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """A stored id of a removed FQP entry gets no default and does not block saving."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_FRANK_ENTRY_ID: "gone-entry-id"},
    )
    result = await open_options(hass, setup_integration.entry_id)
    markers = {str(marker): marker for marker in result["data_schema"].schema}
    assert isinstance(markers[CONF_FRANK_ENTRY_ID], vol.Optional)
    suggested = markers[CONF_FRANK_ENTRY_ID].description["suggested_value"]
    assert suggested is vol.UNDEFINED

    payload = grid_page_payload(frank_config_entry.entry_id)
    payload.pop(CONF_FRANK_ENTRY_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] is None


async def test_options_with_frank_offer_an_optional_field(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """With an FQP entry the field is offered, optional and can be cleared."""
    result = await open_options(hass, setup_integration.entry_id)
    markers = {str(marker): marker for marker in result["data_schema"].schema}
    assert isinstance(markers[CONF_FRANK_ENTRY_ID], vol.Optional)

    payload = grid_page_payload(frank_config_entry.entry_id)
    payload.pop(CONF_FRANK_ENTRY_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] is None


# --- Emergency reserve options step ---------------------------------------

_EMERGENCY_FORM: dict[str, Any] = {
    "emergency_reserve_enabled": True,
    "emergency_has_backup": True,
    "emergency_backup_max_kw": 5.0,
    "emergency_critical_load_kw": 1.5,
    "emergency_latitude": 52.0,
    "emergency_longitude": 5.0,
    "emergency_postcode": "1234",
    "emergency_dso": "liander",
    "emergency_knmi_api_key": "dummy-key",
    "emergency_calendar_entity": "calendar.outages",
    "emergency_target_normal": 30,
    "emergency_target_winter": 40,
    "emergency_target_elevated": 60,
    "emergency_target_storm": 80,
    "emergency_target_announced": 100,
}


async def _emergency_form(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "emergency"}
    )


async def test_emergency_step_defaults_are_off_and_home_location(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The form defaults to disabled, the home location and 30/40/60/80/100."""
    result = await _emergency_form(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["emergency_reserve_enabled"] is False
    assert defaults["emergency_has_backup"] is False
    assert defaults["emergency_latitude"] == hass.config.latitude
    assert defaults["emergency_longitude"] == hass.config.longitude
    assert defaults["emergency_dso"] == "none"
    assert [
        defaults[f"emergency_target_{n}"]
        for n in ("normal", "winter", "elevated", "storm", "announced")
    ] == [30, 40, 60, 80, 100]
    assert "emergency_reserve_enabled" not in setup_integration.options


async def test_emergency_step_saves_all_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Every field is stored flat; targets become fractions."""
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(_EMERGENCY_FORM)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved = result["data"]
    for key, value in _EMERGENCY_FORM.items():
        if key.startswith("emergency_target_"):
            assert saved[key] == pytest.approx(value / 100)
        else:
            assert saved[key] == value


async def test_emergency_step_clears_optional_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An emptied optional field is removed; other options survive."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "emergency_postcode": "1234",
            "emergency_knmi_api_key": "dummy-key",
        },
    )
    before = dict(setup_integration.options)
    form = {
        k: v
        for k, v in _EMERGENCY_FORM.items()
        if k
        not in (
            "emergency_postcode",
            "emergency_knmi_api_key",
            "emergency_calendar_entity",
        )
    }
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "emergency_postcode" not in result["data"]
    assert "emergency_knmi_api_key" not in result["data"]
    for key, value in before.items():
        if not key.startswith("emergency_"):
            assert result["data"][key] == value


@pytest.mark.parametrize("postcode", ["123", "12345", "12a4", "١٢٣٤"])
async def test_emergency_step_rejects_an_invalid_postcode(
    hass: HomeAssistant, setup_integration: MockConfigEntry, postcode: str
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_EMERGENCY_FORM, "emergency_postcode": postcode}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"emergency_postcode": "invalid_postcode"}


@pytest.mark.parametrize(
    "override",
    [{"emergency_target_winter": 20}, {"emergency_target_announced": 70}],
)
async def test_emergency_step_rejects_non_monotonic_targets(
    hass: HomeAssistant, setup_integration: MockConfigEntry, override: dict[str, Any]
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_EMERGENCY_FORM, **override}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"emergency_target_normal": "invalid_emergency_targets"}


@pytest.mark.parametrize(
    "override",
    [{"emergency_target_normal": -1}, {"emergency_target_announced": 101}],
)
async def test_emergency_step_rejects_out_of_range_targets(
    hass: HomeAssistant, setup_integration: MockConfigEntry, override: dict[str, Any]
) -> None:
    """The percent selector itself refuses values outside 0..100."""
    result = await _emergency_form(hass, setup_integration.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**_EMERGENCY_FORM, **override}
        )


async def _outage_form(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "outage"}
    )


async def test_outage_step_renders_with_no_default_selection(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _outage_form(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "outage"
    markers = list(result["data_schema"].schema)
    assert [str(m) for m in markers] == [
        "outage_areas",
        "outage_devices",
        "outage_entities",
        "outage_automatic_control",
        "outage_private_simulation_approved",
    ]
    selection = markers[:3]
    assert all(m.default is vol.UNDEFINED for m in selection)
    assert all(not (m.description or {}).get("suggested_value") for m in selection)


async def test_outage_step_empty_submit_stores_empty_configuration(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    before = dict(setup_integration.options)
    result = await _outage_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(result["data"]) == before
    policy = await OutageConfigStore(hass, setup_integration.entry_id).async_load()
    assert policy.targets == ()


async def test_outage_selection_round_trips_through_the_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    selection = {
        "outage_areas": ["kitchen"],
        "outage_devices": ["dev1", "dev2"],
        "outage_entities": ["switch.boiler"],
    }
    result = await _outage_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], selection
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    store = OutageConfigStore(hass, setup_integration.entry_id)
    policy = await store.async_load()
    assert {(t.kind, t.target_id) for t in policy.targets} == {
        ("area", "kitchen"),
        ("device", "dev1"),
        ("device", "dev2"),
        ("entity", "switch.boiler"),
    }
    assert all(not t.allowed_actions for t in policy.targets)

    # Re-opening suggests the stored selection and keeps nothing as default.
    result = await _outage_form(hass, setup_integration.entry_id)
    suggested = {
        str(m): (m.description or {}).get("suggested_value")
        for m in result["data_schema"].schema
        if str(m) in selection
    }
    assert suggested == selection

    # Deselecting everything clears the store again.
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    fresh = OutageConfigStore(hass, setup_integration.entry_id)
    assert (await fresh.async_load()).targets == ()


_PRIORITIES_FORM = {
    "outage_balance_profile": "intelligent",
    "outage_phase_limit_kw": 3.3,
    "outage_voltage_threshold_v": 150,
    "outage_duration_p50_hours": 4,
    "outage_duration_p90_hours": 16,
    "outage_min_dwell_minutes": 20,
    "outage_protected_extra": [],
}


async def _priorities_form(
    hass: HomeAssistant, entry_id: str, user_input: dict[str, Any] | None = None
) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "outage_priorities"}
    )
    if user_input is None:
        return result
    return await hass.config_entries.options.async_configure(
        result["flow_id"], user_input
    )


async def _store_one_target(hass: HomeAssistant, entry_id: str) -> None:
    result = await _outage_form(hass, entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"outage_devices": ["dev1"]}
    )


async def test_outage_priorities_default_profile_is_intelligent(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _priorities_form(hass, setup_integration.entry_id)
    assert result["step_id"] == "outage_priorities"
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    assert defaults["outage_balance_profile"] == "intelligent"
    assert defaults["outage_phase_limit_kw"] == 3.3
    assert defaults["outage_voltage_threshold_v"] == 150.0
    assert defaults["outage_duration_p50_hours"] == 4.0
    assert defaults["outage_duration_p90_hours"] == 16.0
    assert defaults["outage_min_dwell_minutes"] == 20


async def test_outage_priorities_store_target_profile_and_assumptions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    await _store_one_target(hass, setup_integration.entry_id)
    result = await _priorities_form(
        hass,
        setup_integration.entry_id,
        {
            **_PRIORITIES_FORM,
            "outage_target": "device:dev1",
            "outage_target_priority": "p1",
            "outage_target_actions": ["limit", "off"],
            "outage_balance_profile": "max_autonomy",
            "outage_duration_p50_hours": 6,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    policy = await OutageConfigStore(hass, setup_integration.entry_id).async_load()
    assert policy.balance_profile == "max_autonomy"
    (target,) = policy.targets
    assert (target.priority, target.allowed_actions) == (
        "p1",
        frozenset({"limit", "off"}),
    )
    assert setup_integration.options["outage_duration_p50_hours"] == 6.0


async def test_outage_priorities_reject_p0_with_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    await _store_one_target(hass, setup_integration.entry_id)
    result = await _priorities_form(
        hass,
        setup_integration.entry_id,
        {
            **_PRIORITIES_FORM,
            "outage_target": "device:dev1",
            "outage_target_priority": "p0",
            "outage_target_actions": ["off"],
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_outage_policy"}
    policy = await OutageConfigStore(hass, setup_integration.entry_id).async_load()
    assert policy.targets[0].priority == "p2"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("outage_phase_limit_kw", 0),
        ("outage_phase_limit_kw", 100),
        ("outage_voltage_threshold_v", 400),
        ("outage_duration_p50_hours", -1),
        ("outage_min_dwell_minutes", 0),
        ("outage_duration_p90_hours", 2),  # below the default P50 of 4 h
    ],
)
async def test_outage_priorities_assumptions_are_range_validated(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str, value: float
) -> None:
    result = await _priorities_form(
        hass, setup_integration.entry_id, {**_PRIORITIES_FORM, key: value}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {key: "invalid_outage_assumption"}


async def test_outage_protected_categories_can_grow_but_never_shrink(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.const import (
        OUTAGE_PROTECTED_BASE,
    )

    result = await _priorities_form(
        hass,
        setup_integration.entry_id,
        {**_PRIORITIES_FORM, "outage_protected_extra": ["water", "pets"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["outage_protected_extra"] == ["water", "pets"]

    # Re-open: stored extras and every base category are the form default.
    form = await _priorities_form(hass, setup_integration.entry_id)
    default = next(
        m.default()
        for m in form["data_schema"].schema
        if str(m) == "outage_protected_extra"
    )
    assert set(default) == {*OUTAGE_PROTECTED_BASE, "water", "pets"}

    # Submitting an empty list cannot remove anything.
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {**_PRIORITIES_FORM, "outage_protected_extra": []}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["outage_protected_extra"] == ["water", "pets"]


def _schema_defaults(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }


async def _outage_submit(
    hass: HomeAssistant, entry_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    result = await _outage_form(hass, entry_id)
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


def _with_shadow_export(entry: MockConfigEntry) -> None:
    from custom_components.alpha_ems_manager.ems.outage.state import (
        OutageStateMachine,
    )
    from custom_components.alpha_ems_manager.ems_runtime.outage_shadow import (
        OutageShadow,
    )

    shadow = OutageShadow(OutageStateMachine())
    shadow.summary.cycles = 1
    entry.runtime_data.outage_shadow = shadow


async def test_auto_control_defaults_to_off_and_unapproved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _outage_form(hass, setup_integration.entry_id)
    defaults = _schema_defaults(result)
    assert defaults["outage_automatic_control"] is False
    assert defaults["outage_private_simulation_approved"] is False
    assert not setup_integration.options.get("outage_automatic_control", False)


@pytest.mark.parametrize(
    ("export", "approved"), [(False, False), (True, False), (False, True)]
)
async def test_auto_control_is_rejected_while_the_gate_is_closed(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    export: bool,
    approved: bool,
) -> None:
    if export:
        _with_shadow_export(setup_integration)
    result = await _outage_submit(
        hass,
        setup_integration.entry_id,
        {
            "outage_automatic_control": True,
            "outage_private_simulation_approved": approved,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"outage_automatic_control": "auto_control_gate_closed"}
    assert not setup_integration.options.get("outage_automatic_control", False)


async def test_auto_control_can_be_enabled_with_evidence_and_approval(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    _with_shadow_export(setup_integration)
    await OutageApprovalStore(hass, setup_integration.entry_id).async_save(
        {"shadow_days": [f"2026-12-0{d}" for d in range(1, 8)]}
    )
    result = await _outage_submit(
        hass,
        setup_integration.entry_id,
        {
            "outage_automatic_control": True,
            "outage_private_simulation_approved": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["outage_automatic_control"] is True
    stored = await OutageApprovalStore(hass, setup_integration.entry_id).async_load()
    assert stored["simulation_approved"] is True
    assert isinstance(stored["approved_at"], str)


async def test_auto_control_is_rejected_with_too_few_shadow_days(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    _with_shadow_export(setup_integration)
    await OutageApprovalStore(hass, setup_integration.entry_id).async_save(
        {"shadow_days": [f"2026-12-0{d}" for d in range(1, 7)]}
    )
    result = await _outage_submit(
        hass,
        setup_integration.entry_id,
        {
            "outage_automatic_control": True,
            "outage_private_simulation_approved": True,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"outage_automatic_control": "auto_control_gate_closed"}
    assert result["description_placeholders"] == {
        "shadow_days": "6",
        "required_days": "7",
    }


async def test_outage_step_shows_the_shadow_progress(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    await OutageApprovalStore(hass, setup_integration.entry_id).async_save(
        {"shadow_days": ["2026-12-01", "2026-12-02", "2026-12-02"]}
    )
    result = await _outage_form(hass, setup_integration.entry_id)
    assert result["description_placeholders"] == {
        "shadow_days": "2",
        "required_days": "7",
    }
    assert not setup_integration.options.get("outage_automatic_control", False)


async def test_approval_flag_persists_and_can_be_cleared(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    def store() -> OutageApprovalStore:
        # A fresh instance each time: a Store caches what it loaded.
        return OutageApprovalStore(hass, setup_integration.entry_id)

    result = await _outage_submit(
        hass, setup_integration.entry_id, {"outage_private_simulation_approved": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (await store().async_load())["simulation_approved"] is True
    form = await _outage_form(hass, setup_integration.entry_id)
    defaults = _schema_defaults(form)
    assert defaults["outage_private_simulation_approved"] is True
    hass.config_entries.options.async_abort(form["flow_id"])
    result = await _outage_submit(
        hass, setup_integration.entry_id, {"outage_private_simulation_approved": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (await store().async_load()) == {
        "simulation_approved": False,
        "approved_at": None,
        "shadow_forced": False,
        "shadow_days": [],
        "shadow_cycles_total": 0,
        "shadow_safety_hits": 0,
    }


async def test_a_corrupt_approval_file_reads_as_not_approved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_store import OutageApprovalStore

    store = OutageApprovalStore(hass, setup_integration.entry_id)
    await store.async_save({"simulation_approved": "yes"})
    assert (await store.async_load())["simulation_approved"] is False


pytestmark = pytest.mark.usefixtures("full_profile")
