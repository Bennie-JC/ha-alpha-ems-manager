"""The config and options flows.

The flow's job is to stop a bad selection from ever reaching the learning
pipeline. Most of these tests are therefore about rejection: wrong unit, wrong
device class, missing entity, non-numeric state.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import ADVANCED_MENU_STEPS
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_EV_POWER_ENTITY,
    CONF_FRANK_ENTRY_ID,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HAS_PV,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
    CONF_SOLCAST_ENTRY_ID,
    CONF_USE_PV_FORECAST,
    DEFAULT_BATTERY_MIN_SOC_PERCENT,
    DEFAULT_BATTERY_POWER_SIGN,
    DEFAULT_GRID_POWER_SIGN,
    DOMAIN,
    DOMAIN_FRANK,
    DOMAIN_SOLCAST,
    SIGN_BATTERY_POSITIVE_IS_CHARGE,
    SIGN_GRID_NEGATIVE_IS_IMPORT,
)
from custom_components.alpha_ems_manager.ems.ev.const import CONF_EV_SOC_ENTITY
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled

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
from .tariff_clock import pinned_2026_clock  # noqa: F401

# An alternative grid meter, to prove HomeWizard is not special-cased.
DSMR_GRID = "sensor.dsmr_power_delivered"


#: A plausible 10 kWh battery with a 5 kW inverter, used wherever a test needs
#: the Phase-3 planning figures to be present and does not care what they are.
BATTERY_PLANNING = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
}


def battery_options_payload(**overrides: Any) -> dict[str, Any]:
    """Return a valid submission for the battery-planning options page."""
    return {**BATTERY_PLANNING, **overrides}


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
        if page in ADVANCED_MENU_STEPS:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "advanced_menu"}
            )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
    return result


#: Source keys of each options page that replaced the single ``sources`` page.
SOURCE_PAGES: dict[str, tuple[str, ...]] = {
    "grid": (
        CONF_HOUSE_LOAD_ENTITY,
        CONF_GRID_POWER_ENTITY,
        CONF_GRID_POWER_SIGN,
        CONF_FRANK_ENTRY_ID,
    ),
    # The technical optional meters live on the Advanced page.
    "advanced": (
        CONF_DAILY_HOUSE_LOAD_ENTITY,
        CONF_GRID_IMPORT_ENERGY_ENTITY,
        CONF_GRID_EXPORT_ENERGY_ENTITY,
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


# -- guided setup ------------------------------------------------------------


SAFETY_INPUT: dict[str, Any] = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    "grid_connection_kw": 10.0,
    CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
    CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
}


async def _guided_setup(hass: HomeAssistant) -> dict[str, Any]:
    """Run the guided flow up to its summary step."""
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "welcome"
    assert not result["data_schema"].schema
    result = await flow.async_configure(result["flow_id"], {})
    hass.states.async_set("sensor.grid_power", "100", {"unit_of_measurement": "W"})
    while result["step_id"] != "summary":
        payload: dict[str, Any] = {}
        if result["step_id"] == "missing":
            payload = {"grid_power_entity": "sensor.grid_power"}
        if result["step_id"] == "safety":
            payload = {
                CONF_BATTERY_CAPACITY_KWH: 10.0,
                CONF_BATTERY_MAX_CHARGE_KW: 5.0,
                CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
                "grid_connection_kw": 10.0,
                CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
                CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
                CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
            }
        result = await flow.async_configure(result["flow_id"], payload)
    return result


async def test_the_guided_setup_creates_the_entry(hass: HomeAssistant) -> None:
    """The remaining flow still ends in a config entry."""
    result = await _guided_setup(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Alpha EMS"
    assert result["data"][CONF_BATTERY_CAPACITY_KWH] == 10.0


async def test_the_summary_stores_detected_sources(hass: HomeAssistant) -> None:
    """Accepted detected sensors reach the entry data; the draft still wins."""
    from custom_components.alpha_ems_manager.setup_profile import (
        InstallationProfile as WizardProfile,
    )
    from custom_components.alpha_ems_manager.setup_profile import (
        set_profile_provider,
    )

    sources = (
        ("battery_soc_entity", "sensor.det_soc"),
        ("pv_power_entity", "sensor.det_pv"),
        ("grid_power_entity", "sensor.det_grid"),
    )
    set_profile_provider(lambda _hass: WizardProfile(sources=sources))
    try:
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flow.async_configure(result["flow_id"], {})
        while result["step_id"] != "summary":
            payload: dict[str, Any] = {}
            assert result["step_id"] != "missing"
            if result["step_id"] == "safety":
                payload = {
                    CONF_BATTERY_CAPACITY_KWH: 10.0,
                    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
                    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
                    "grid_connection_kw": 10.0,
                    CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
                    CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
                    CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
                }
            result = await flow.async_configure(result["flow_id"], payload)
        result = await flow.async_configure(result["flow_id"], {})
    finally:
        set_profile_provider(None)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["battery_soc_entity"] == "sensor.det_soc"
    assert result["data"]["pv_power_entity"] == "sensor.det_pv"


async def test_a_complete_detection_skips_the_missing_step(
    hass: HomeAssistant,
) -> None:
    """Safety then supplier reach the summary; the missing step never shows."""
    from custom_components.alpha_ems_manager.setup_profile import (
        InstallationProfile as WizardProfile,
    )
    from custom_components.alpha_ems_manager.setup_profile import (
        set_profile_provider,
    )

    set_profile_provider(
        lambda _hass: WizardProfile(sources=(("grid_power_entity", "sensor.det_grid"),))
    )
    try:
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "safety"
        result = await flow.async_configure(result["flow_id"], SAFETY_INPUT)
        assert result["step_id"] == "supplier"
        result = await flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "summary"
    finally:
        set_profile_provider(None)


@pytest.mark.usefixtures("pinned_2026_clock")
async def test_the_wizard_confirms_supplier_terms_once(hass: HomeAssistant) -> None:
    """The terms step lists the four terms; confirming stores the options keys."""
    from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms
    from custom_components.alpha_ems_manager.setup_profile import (
        InstallationProfile as WizardProfile,
    )
    from custom_components.alpha_ems_manager.setup_profile import (
        set_profile_provider,
    )
    from custom_components.alpha_ems_manager.supplier_catalogue import (
        SupplierChoice,
        set_supplier_provider,
    )

    registry = load_bundled()
    today = dt_util.now().date()
    pick = next(
        (
            p
            for p in registry.profiles
            if p.valid_from <= today and (p.valid_to is None or today < p.valid_to)
        ),
        None,
    )
    assert pick is not None
    choice = SupplierChoice(pick.supplier_id, pick.contract_id)

    async def provider(_hass, _today):
        return (choice,)

    set_supplier_provider(provider)
    set_profile_provider(
        lambda _hass: WizardProfile(sources=(("grid_power_entity", "sensor.det_grid"),))
    )
    try:
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flow.async_configure(result["flow_id"], {})
        result = await flow.async_configure(result["flow_id"], SAFETY_INPUT)
        result = await flow.async_configure(
            result["flow_id"], {"supplier_choice": choice.value}
        )
        assert result["step_id"] == "supplier_terms"
        text = result["description_placeholders"]["terms"]
        for name in ("Mark-up", "Feed-in compensation", "VAT", "Energy tax"):
            assert name in text
        assert "from " in text
        assert "unconfirmed" in text
        result = await flow.async_configure(
            result["flow_id"], {"confirm_profile": True}
        )
        assert result["step_id"] == "summary"
        result = await flow.async_configure(result["flow_id"], {})
    finally:
        set_supplier_provider(None)
        set_profile_provider(None)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    terms = UserTerms.from_dict(
        result["data"]["user_terms"],
        registry=registry,
        supplier_id=pick.supplier_id,
        contract_id=pick.contract_id,
        today=today,
    )
    assert terms.is_confirmed(pick)


async def test_an_unconfirmed_wizard_terms_step_stores_nothing(
    hass: HomeAssistant,
) -> None:
    """Submitting the terms step unticked stores no confirmation."""
    from custom_components.alpha_ems_manager.setup_profile import (
        InstallationProfile as WizardProfile,
    )
    from custom_components.alpha_ems_manager.setup_profile import (
        set_profile_provider,
    )
    from custom_components.alpha_ems_manager.supplier_catalogue import (
        async_supplier_choices,
    )

    set_profile_provider(
        lambda _hass: WizardProfile(sources=(("grid_power_entity", "sensor.det_grid"),))
    )
    try:
        choice = (await async_supplier_choices(hass, dt_util.now().date()))[0]
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flow.async_configure(result["flow_id"], {})
        result = await flow.async_configure(result["flow_id"], SAFETY_INPUT)
        result = await flow.async_configure(
            result["flow_id"], {"supplier_choice": choice.value}
        )
        result = await flow.async_configure(
            result["flow_id"], {"confirm_profile": False}
        )
        result = await flow.async_configure(result["flow_id"], {})
    finally:
        set_profile_provider(None)
    assert "user_terms" not in result["data"]
    assert result["data"]["supplier_id"] == choice.supplier_id


async def test_an_undetected_grid_meter_still_asks_the_missing_step(
    hass: HomeAssistant,
) -> None:
    """No grid meter and no safe default: the missing step asks for it."""
    from custom_components.alpha_ems_manager.setup_profile import (
        InstallationProfile as WizardProfile,
    )
    from custom_components.alpha_ems_manager.setup_profile import (
        set_profile_provider,
    )

    set_profile_provider(lambda _hass: WizardProfile())
    try:
        flow = hass.config_entries.flow
        result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "safety"
        result = await flow.async_configure(result["flow_id"], SAFETY_INPUT)
        assert result["step_id"] == "missing"
        assert {str(k) for k in result["data_schema"].schema} == {"grid_power_entity"}
    finally:
        set_profile_provider(None)


async def test_a_second_instance_can_be_added(hass: HomeAssistant) -> None:
    """Two houses, two entries. Nothing aborts as already-configured."""
    for _ in range(2):
        result = await _guided_setup(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_the_classic_toggle_and_manual_steps_are_gone(
    hass: HomeAssistant,
) -> None:
    """The retired manual steps are neither reachable nor offered."""
    from custom_components.alpha_ems_manager.config_flow import (
        AlphaEmsConfigFlow,
        AlphaEmsOptionsFlow,
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"classic_setup": True}
        )
    for step in ("identity", "battery", "solar", "grid", "sources"):
        assert not hasattr(AlphaEmsConfigFlow, f"async_step_{step}")
    assert not hasattr(AlphaEmsOptionsFlow, "async_step_sources")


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
    for page in ("grid", "solar", "battery", "advanced"):
        result = await open_options(hass, setup_integration.entry_id, page)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == page
        found = {
            str(marker)
            for marker in result["data_schema"].schema
            if not str(marker).startswith("clear_")
        }
        if page == "advanced":
            found &= set(SOURCE_PAGES["advanced"])
        keys |= found
    # The planning figures and the learned-efficiency override are not sources.
    keys -= set(BATTERY_PLANNING) | {
        "inverter_ac_max_kw",
        "inverter_model",
        CONF_BATTERY_EFFICIENCY_OVERRIDE,
        CONF_BOILER_KWH_DAY_OVERRIDE,
        CONF_EV_KWH_DAY_OVERRIDE,
    }
    # Every source listed in the README as changeable, plus the Solcast slot,
    # which is always rendered but only required when the forecast is enabled,
    # and the optional import and export counters, rendered always and required never.
    assert keys == set(options_payload(frank_config_entry.entry_id)) | {
        CONF_SOLCAST_ENTRY_ID,
        CONF_GRID_EXPORT_ENERGY_ENTITY,
        CONF_GRID_IMPORT_ENERGY_ENTITY,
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
    # An absent field keeps its stored value; the clear checkbox empties it.
    payload[f"clear_{CONF_PV_POWER_ENTITY}"] = True
    keys = (*SOURCE_PAGES["solar"], f"clear_{CONF_PV_POWER_ENTITY}")

    result = await open_options(hass, setup_integration.entry_id, "solar")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {k: v for k, v in payload.items() if k in keys}
    )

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
    await submit_sources(hass, setup_integration.entry_id, payload)
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_DAILY_HOUSE_LOAD_ENTITY] == DAILY_HOUSE_LOAD

    # A real advanced submit carries its other fields and omits
    # the cleared meter.
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            f"clear_{CONF_DAILY_HOUSE_LOAD_ENTITY}": True,
        },
    )
    await hass.async_block_till_done()

    # Recorded as an explicit None rather than removed: the effective config
    # falls back to entry.data, so a missing key would restore the old value.
    assert setup_integration.options[CONF_DAILY_HOUSE_LOAD_ENTITY] is None
    assert setup_integration.runtime_data.config.daily_house_load_entity is None


async def test_grid_import_counter_is_optional_stored_and_clearable(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """The import counter renders first, reaches the config and clears to None."""
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    markers = list(result["data_schema"].schema)
    names = [str(m) for m in markers]
    assert names.index(CONF_GRID_IMPORT_ENERGY_ENTITY) < names.index(
        CONF_GRID_EXPORT_ENERGY_ENTITY
    )
    marker = markers[names.index(CONF_GRID_IMPORT_ENERGY_ENTITY)]
    assert isinstance(marker, vol.Optional)
    assert setup_integration.runtime_data.config.grid_import_energy_entity is None

    set_sensor(hass, "sensor.p1_import_total", 100, "kWh", "energy")
    payload = options_payload(
        frank_config_entry.entry_id,
        **{CONF_GRID_IMPORT_ENERGY_ENTITY: "sensor.p1_import_total"},
    )
    await submit_sources(hass, setup_integration.entry_id, payload)
    await hass.async_block_till_done()
    assert (
        setup_integration.runtime_data.config.grid_import_energy_entity
        == "sensor.p1_import_total"
    )

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            f"clear_{CONF_GRID_IMPORT_ENERGY_ENTITY}": True,
        },
    )
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_GRID_IMPORT_ENERGY_ENTITY] is None
    assert setup_integration.runtime_data.config.grid_import_energy_entity is None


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
        if key != "value_origin":
            assert options[key] == old


async def test_options_economics_form_serialises_with_expected_life(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The new field is optional (absent submits cleanly) and has no default."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    life = next(f for f in fields if f["name"] == "battery_expected_life_cycles")
    assert life["optional"] is True
    assert life["selector"]["number"]["min"] == 100
    assert life["selector"]["number"]["max"] == 20000
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "battery_expected_life_cycles" not in setup_integration.options


@pytest.mark.parametrize("stored", [{}, {"dwell_run_shift": False}])
async def test_options_economics_dwell_run_shift_defaults_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option serialises, defaults to off (also when absent) and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("dwell_run_shift", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    assert SourceConfig.from_entry(setup_integration).dwell_run_shift is False
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    names = [f["name"] for f in fields]
    assert names.index("dwell_run_shift") == names.index("allow_battery_export") + 1
    field = next(f for f in fields if f["name"] == "dwell_run_shift")
    assert field["default"] is False
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["dwell_run_shift"] is False


@pytest.mark.parametrize(
    "stored", [{}, {"battery_investment_require_configured": False}]
)
async def test_options_economics_require_configured_defaults_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option serialises like the frontend, defaults to off and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("battery_investment_require_configured", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    config = SourceConfig.from_entry(setup_integration)
    assert config.battery_investment_require_configured is False
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(
        f for f in fields if f["name"] == "battery_investment_require_configured"
    )
    assert field["default"] is False
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["battery_investment_require_configured"] is False


async def test_options_economics_dwell_run_shift_stored_true_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored True reaches the coordinator config and survives a submit."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "dwell_run_shift": True},
    )
    assert SourceConfig.from_entry(setup_integration).dwell_run_shift is True
    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["dwell_run_shift"] is True


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"battery_wear_basis": None},
        {"battery_wear_basis": "marginal"},
        {"battery_wear_basis": "gone"},
    ],
)
async def test_options_economics_wear_basis_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The wear basis select serialises like the frontend and submits the defaults."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "battery_wear_basis")
    assert field["optional"] is True
    assert field["selector"]["select"]["options"] == [
        "current",
        "marginal",
        "throughput_bound",
    ]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    "stored",
    [{}, {"min_charge_net_benefit_eur": None}, {"min_charge_net_benefit_eur": 0.5}],
)
async def test_min_charge_net_benefit_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option is offered with a default, serialises and submits cleanly."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "min_charge_net_benefit_eur")
    suggested = field["description"]["suggested_value"]
    assert suggested == stored.get("min_charge_net_benefit_eur", 0.02)
    assert field["selector"]["number"]["min"] == 0.0
    assert field["selector"]["number"]["max"] == 5.0
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Submitting the untouched page leaves the stored value alone.
    assert setup_integration.options.get("min_charge_net_benefit_eur", 0.02) == (
        suggested
    )


async def test_hold_threshold_serialises_and_accepts_its_default(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The hold threshold has a 0.02 default, a 0..1 range and submits cleanly."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "battery_hold_threshold_eur_per_kwh")
    assert field["description"]["suggested_value"] == 0.02
    assert field["selector"]["number"]["min"] == 0.0
    assert field["selector"]["number"]["max"] == 1.0
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"battery_warranty_cycles": 4000, "battery_residual_value_percent": 25},
        {"battery_warranty_cycles": None, "battery_residual_value_percent": None},
        {"battery_expected_life_cycles": 6000, "battery_warranty_cycles": 4000},
        {"battery_expected_life_cycles": None},
    ],
    ids=["nothing", "both", "none", "life_and_legacy", "life_none"],
)
async def test_wear_fields_serialise_and_accept_the_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The wear inputs serialise like the frontend does and submit cleanly."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    names = [f["name"] for f in fields]
    assert names.index("battery_expected_life_cycles") == (
        names.index("battery_subsidy_eur") + 1
    )
    assert names.index("battery_warranty_cycles") == (
        names.index("battery_expected_life_cycles") + 1
    )
    assert names.index("battery_residual_value_percent") == (
        names.index("battery_warranty_cycles") + 1
    )
    by_name = {f["name"]: f for f in fields}
    for key in (
        "battery_expected_life_cycles",
        "battery_warranty_cycles",
        "battery_residual_value_percent",
    ):
        suggested = by_name[key]["description"]["suggested_value"]
        assert suggested == stored.get(key)

    payload: dict[str, Any] = {}
    for field in fields:
        value = field.get("default")
        if value is None:
            value = (field.get("description") or {}).get("suggested_value")
        if value not in (None, ""):
            payload[field["name"]] = value
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_wear_fields_survive_saving_another_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Stored warranty cycles and residual value are kept when another page saves."""
    from custom_components.alpha_ems_manager.const import CONF_SCHEDULE_ENABLED

    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_warranty_cycles": 4000,
            "battery_residual_value_percent": 25,
        },
    )
    result = await open_options(hass, setup_integration.entry_id, "control")
    form_defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**form_defaults, CONF_SCHEDULE_ENABLED: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["battery_warranty_cycles"] == 4000
    assert setup_integration.options["battery_residual_value_percent"] == 25


async def test_stored_export_margin_survives_saving_another_page(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored battery export margin is kept when another page is saved and it
    reaches the planner as ``Problem.export_margin_eur_kwh``."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.const import (
        CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH as MARGIN,
    )

    from .test_ems_bridge import NOW, _snap

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {MARGIN: 0.035}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options[MARGIN] == 0.035

    # Save a different page with its own form defaults.
    result = await open_options(hass, setup_integration.entry_id, "control")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    assert MARGIN not in defaults
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options[MARGIN] == 0.035

    config = setup_integration.runtime_data.config
    assert config.battery_export_margin_eur_per_kwh == 0.035
    snap = ems_bridge.snapshot_from_coordinator(SimpleNamespace(config=config), NOW)
    assert snap.battery_export_margin_eur_per_kwh == 0.035
    from dataclasses import replace

    built = ems_bridge.build_problem_inputs(
        replace(
            _snap(),
            battery_export_margin_eur_per_kwh=snap.battery_export_margin_eur_per_kwh,
        )
    )
    assert built.inputs is not None
    assert built.inputs.problem.export_margin_eur_kwh == 0.035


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
        result["flow_id"], {**defaults, f"clear_{CONF_MAX_EXPORT_KW}": True}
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
    assert suggested is None

    payload = grid_page_payload(frank_config_entry.entry_id)
    payload.pop(CONF_FRANK_ENTRY_ID)
    payload[f"clear_{CONF_FRANK_ENTRY_ID}"] = True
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
    payload[f"clear_{CONF_FRANK_ENTRY_ID}"] = True
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_FRANK_ENTRY_ID] is None


def _sources_suggestion(result: dict[str, Any], key: str) -> Any:
    markers = {str(marker): marker for marker in result["data_schema"].schema}
    if key not in markers:
        return None
    return markers[key].description["suggested_value"]


@pytest.mark.parametrize(
    ("key", "domain"),
    [(CONF_FRANK_ENTRY_ID, DOMAIN_FRANK), (CONF_SOLCAST_ENTRY_ID, DOMAIN_SOLCAST)],
)
@pytest.mark.parametrize("stored", ["absent", "none", "value"])
@pytest.mark.parametrize("extra", [0, 1, 2])
async def test_sole_entry_is_suggested_only_for_a_never_stored_key(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    key: str,
    domain: str,
    stored: str,
    extra: int,
) -> None:
    """One entry and a never-stored key is suggested; stored values always win."""
    for entry in hass.config_entries.async_entries(domain):
        await hass.config_entries.async_remove(entry.entry_id)
    entries = [
        MockConfigEntry(domain=domain, title=f"Entry {i}", unique_id=f"u{i}")
        for i in range(extra)
    ]
    for entry in entries:
        entry.add_to_hass(hass)
    data = {k: v for k, v in setup_integration.data.items() if k != key}
    options = {k: v for k, v in setup_integration.options.items() if k != key}
    if stored == "none":
        options[key] = None
    elif stored == "value":
        options[key] = entries[0].entry_id if entries else "gone"
    hass.config_entries.async_update_entry(
        setup_integration, data=data, options=options
    )

    page = "grid" if key == CONF_FRANK_ENTRY_ID else "solar"
    result = await open_options(hass, setup_integration.entry_id, page)
    suggested = _sources_suggestion(result, key)

    if (stored == "absent" and extra == 1) or (stored == "value" and extra):
        assert suggested == entries[0].entry_id
    else:
        assert suggested is None


# --- Emergency reserve options step ---------------------------------------

_EMERGENCY_FORM: dict[str, Any] = {
    "emergency_reserve_enabled": True,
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
    assert defaults["emergency_latitude"] == hass.config.latitude
    assert defaults["emergency_longitude"] == hass.config.longitude
    assert defaults["emergency_dso"] == "none"
    assert [
        defaults[f"emergency_target_{n}"]
        for n in ("normal", "winter", "elevated", "storm", "announced")
    ] == [30, 40, 60, 80, 100]
    assert "emergency_reserve_enabled" not in setup_integration.options


async def test_emergency_step_work_mode_options_serialise_and_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-8: both outage detection fields render, serialise and are stored."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    bad_key, flag_key = "outage_work_mode_bad_values", "outage_numeric_ups_code_enabled"
    # Stale shapes: None, a mix of text, numbers and blanks.
    for stored in (None, [], ["backup", 2, 2.0, "", None]):
        hass.config_entries.async_update_entry(
            setup_integration, options={**setup_integration.options, bad_key: stored}
        )
        result = await _emergency_form(hass, setup_integration.entry_id)
        fields = voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
        json_dumps(fields)
        by_name = {f["name"]: f for f in fields}
        assert bad_key in by_name and flag_key in by_name
        assert by_name[flag_key]["default"] is True
        suggested = by_name[bad_key].get("description", {}).get("suggested_value")
        assert suggested in (
            None,
            ["backup", "2", "2.0"],
        )
    result = await _emergency_form(hass, setup_integration.entry_id)
    submitted = {
        **_EMERGENCY_FORM,
        bad_key: [" backup ", "2", ""],
        flag_key: True,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submitted
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][bad_key] == ["backup", "2"]
    assert result["data"][flag_key] is True


async def test_emergency_step_clearing_the_bad_list_removes_it(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    key = "outage_work_mode_bad_values"
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, key: ["backup"]}
    )
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(_EMERGENCY_FORM)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert key not in result["data"]
    assert result["data"].get("outage_numeric_ups_code_enabled", True) is True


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


_WINTER_MONTH_KEYS = ("emergency_winter_start_month", "emergency_winter_end_month")


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({}, (12, 2)),
        ({_WINTER_MONTH_KEYS[0]: 11, _WINTER_MONTH_KEYS[1]: 3}, (11, 3)),
        # Stale or invalid stored values show the default, never an error.
        ({_WINTER_MONTH_KEYS[0]: 0, _WINTER_MONTH_KEYS[1]: "x"}, (12, 2)),
        ({_WINTER_MONTH_KEYS[0]: None, _WINTER_MONTH_KEYS[1]: 13}, (12, 2)),
    ],
)
async def test_emergency_winter_months_serialise_and_keep_the_defaults(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    stored: dict[str, Any],
    expected: tuple[int, int],
) -> None:
    """Both month fields serialise like the frontend and submit unchanged."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await _emergency_form(hass, setup_integration.entry_id)
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    by_name = {f["name"]: f for f in fields}
    for key, value in zip(_WINTER_MONTH_KEYS, expected, strict=True):
        assert by_name[key]["required"] is True
        assert by_name[key]["default"] == value
        number = by_name[key]["selector"]["number"]
        assert (number["min"], number["max"], number["step"]) == (1, 12, 1)
    submitted = {
        k: v for k, v in _EMERGENCY_FORM.items() if not k.startswith("emergency_target")
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submitted
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved = [result["data"][key] for key in _WINTER_MONTH_KEYS]
    assert saved == list(expected)
    assert all(type(v) is int for v in saved)


async def test_emergency_step_stores_the_winter_months_as_integers(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**_EMERGENCY_FORM, _WINTER_MONTH_KEYS[0]: 10.0, _WINTER_MONTH_KEYS[1]: 4.0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [result["data"][k] for k in _WINTER_MONTH_KEYS] == [10, 4]
    assert all(type(result["data"][k]) is int for k in _WINTER_MONTH_KEYS)


@pytest.mark.parametrize("value", [0, 13])
async def test_emergency_step_rejects_an_out_of_range_winter_month(
    hass: HomeAssistant, setup_integration: MockConfigEntry, value: int
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**_EMERGENCY_FORM, _WINTER_MONTH_KEYS[0]: value}
        )
    # Failed validation raises before the step runs; nothing was stored.
    assert _WINTER_MONTH_KEYS[0] not in setup_integration.options


async def test_emergency_step_drops_removed_backup_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Stored backup/UPS keys are ignored on load and gone after a save."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "emergency_has_backup": True,
            "emergency_backup_max_kw": 5.0,
            "outage_detect_ups_bypass": "sensor.synthetic_ups",
        },
    )
    result = await _emergency_form(hass, setup_integration.entry_id)
    schema_keys = {str(k) for k in result["data_schema"].schema}
    assert "emergency_has_backup" not in schema_keys
    assert "emergency_backup_max_kw" not in schema_keys
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(_EMERGENCY_FORM)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in (
        "emergency_has_backup",
        "emergency_backup_max_kw",
        "outage_detect_ups_bypass",
    ):
        assert key not in result["data"]


_OPTIONAL_STORED = {
    "emergency_postcode": "1234",
    "emergency_knmi_api_key": "dummy-key",
    "emergency_critical_load_kw": 2.5,
    "emergency_calendar_entity": "calendar.outages",
}
_OUTAGE_STORED = {
    "outage_areas": ["kitchen"],
    "outage_devices": ["dev1"],
    "outage_entities": ["switch.boiler"],
}
_NON_OPTIONAL_FORM = {
    k: v for k, v in _EMERGENCY_FORM.items() if k not in _OPTIONAL_STORED
}


async def _seed_emergency(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **_OPTIONAL_STORED}
    )
    result = await _outage_form(hass, entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(_OUTAGE_STORED)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    hass.config_entries.async_update_entry(entry, options=dict(result["data"]))
    assert (await OutageConfigStore(hass, entry.entry_id).async_load()).targets


async def _outage_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    policy = await OutageConfigStore(hass, entry.entry_id).async_load()
    return {t.target_id for t in policy.targets}


async def test_emergency_step_keeps_stored_values_when_keys_are_absent(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Absent optional keys and an absent outage selection keep their values."""
    await _seed_emergency(hass, setup_integration)
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], dict(_NON_OPTIONAL_FORM)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key, value in _OPTIONAL_STORED.items():
        assert result["data"][key] == value
    assert await _outage_ids(hass, setup_integration) == {
        "kitchen",
        "dev1",
        "switch.boiler",
    }


async def test_emergency_step_keeps_winter_window_when_months_are_absent(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An unrelated save without the month fields keeps a stored winter window."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "emergency_winter_start_month": 11,
            "emergency_winter_end_month": 3,
        },
    )
    result = await _emergency_form(hass, setup_integration.entry_id)
    form = {
        k: v
        for k, v in _NON_OPTIONAL_FORM.items()
        if k not in ("emergency_winter_start_month", "emergency_winter_end_month")
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["emergency_winter_start_month"] == 11
    assert result["data"]["emergency_winter_end_month"] == 3


async def test_emergency_step_clears_present_empty_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A key present with an empty value clears it; other options survive."""
    await _seed_emergency(hass, setup_integration)
    before = dict(setup_integration.options)
    form = {
        **_NON_OPTIONAL_FORM,
        "emergency_postcode": "",
        "emergency_knmi_api_key": "",
        **{key: [] for key in _OUTAGE_STORED},
    }
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in ("emergency_postcode", "emergency_knmi_api_key"):
        assert key not in result["data"]
    assert await _outage_ids(hass, setup_integration) == set()
    for key, value in before.items():
        if not key.startswith("emergency_") and key != "value_origin":
            assert result["data"][key] == value


# The load, calendar and outage entity fields cannot carry the marker or an
# empty value: their number and entity selectors reject it before the step
# runs, so those are cleared through emergency_clear_fields (tested below).
@pytest.mark.parametrize(
    "key",
    [
        "emergency_postcode",
        "emergency_knmi_api_key",
        "outage_areas",
        "outage_devices",
    ],
)
async def test_emergency_step_ignores_the_redaction_marker(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    """The marker never overwrites or wipes a stored value, in any field."""
    await _seed_emergency(hass, setup_integration)
    value: Any = ["**REDACTED**"] if key.startswith("outage_") else "**REDACTED**"
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_NON_OPTIONAL_FORM, key: value}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for stored_key, stored in _OPTIONAL_STORED.items():
        assert result["data"][stored_key] == stored
    assert "**REDACTED**" not in str(result["data"])
    assert await _outage_ids(hass, setup_integration) == {
        "kitchen",
        "dev1",
        "switch.boiler",
    }


_CLEAR_KEYS = [*_OPTIONAL_STORED, *_OUTAGE_STORED]


@pytest.mark.parametrize("key", _CLEAR_KEYS)
async def test_emergency_clear_fields_removes_only_the_selected_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    """Each clearable key is cleared on its own; everything else is kept."""
    await _seed_emergency(hass, setup_integration)
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_NON_OPTIONAL_FORM, "emergency_clear_fields": [key]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "emergency_clear_fields" not in result["data"]
    for stored_key, stored in _OPTIONAL_STORED.items():
        if stored_key == key:
            assert stored_key not in result["data"]
        else:
            assert result["data"][stored_key] == stored
    expected = {"kitchen", "dev1", "switch.boiler"}
    cleared = {
        "outage_areas": "kitchen",
        "outage_devices": "dev1",
        "outage_entities": "switch.boiler",
    }
    expected.discard(cleared.get(key, ""))
    assert await _outage_ids(hass, setup_integration) == expected
    assert "emergency_clear_fields" not in setup_integration.options


async def test_emergency_clear_fields_wins_over_a_submitted_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _seed_emergency(hass, setup_integration)
    form = {
        **_NON_OPTIONAL_FORM,
        "emergency_postcode": "5678",
        "emergency_clear_fields": ["emergency_postcode", "outage_devices"],
        "outage_devices": ["dev1", "dev2"],
    }
    result = await _emergency_form(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "emergency_postcode" not in result["data"]
    assert await _outage_ids(hass, setup_integration) == {"kitchen", "switch.boiler"}


async def test_emergency_clear_field_lists_exactly_the_clearable_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    field = next(
        v
        for m, v in result["data_schema"].schema.items()
        if str(m) == "emergency_clear_fields"
    )
    assert field.config["multiple"] is True
    assert field.config["translation_key"] == "emergency_clear_fields"
    assert field.config["options"] == [
        "emergency_critical_load_kw",
        "emergency_postcode",
        "emergency_knmi_api_key",
        "emergency_calendar_entity",
        "outage_areas",
        "outage_devices",
        "outage_entities",
    ]


async def test_emergency_clear_field_has_no_default_or_suggestion(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _emergency_form(hass, setup_integration.entry_id)
    marker = next(
        m for m in result["data_schema"].schema if str(m) == "emergency_clear_fields"
    )
    assert isinstance(marker, vol.Optional)
    assert marker.default is vol.UNDEFINED
    assert not (marker.description or {}).get("suggested_value")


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


_OUTAGE_SELECTION_KEYS = {
    "outage_areas",
    "outage_devices",
    "outage_entities",
    "outage_private_simulation_approved",
}


async def _outage_form(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "emergency"}
    )


async def test_outage_step_renders_with_no_default_selection(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _outage_form(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "emergency"
    markers = list(result["data_schema"].schema)
    names = [str(m) for m in markers]
    assert names[-7:] == [
        "outage_areas",
        "outage_devices",
        "outage_entities",
        "outage_automatic_control",
        "outage_private_simulation_approved",
        "outage_work_mode_bad_values",
        "outage_numeric_ups_code_enabled",
    ]
    assert "emergency_reserve_enabled" in names
    selection = markers[-7:-4]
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
    # The merged page also saves its defaulted emergency fields; no outage
    # selection key ever lands in the options.
    assert {k: v for k, v in before.items() if k != "value_origin"}.items() <= dict(
        result["data"]
    ).items()
    assert not {k for k in result["data"] if k in _OUTAGE_SELECTION_KEYS}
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

    # Submitting empty selections clears the store again.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {key: [] for key in selection}
    )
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


async def test_outage_priorities_store_profile_and_assumptions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore

    await _store_one_target(hass, setup_integration.entry_id)
    result = await _priorities_form(
        hass,
        setup_integration.entry_id,
        {
            **_PRIORITIES_FORM,
            "outage_balance_profile": "max_autonomy",
            "outage_duration_p50_hours": 6,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    policy = await OutageConfigStore(hass, setup_integration.entry_id).async_load()
    assert policy.balance_profile == "max_autonomy"
    (target,) = policy.targets
    assert (target.priority, target.allowed_actions) == ("p2", frozenset())
    assert setup_integration.options["outage_duration_p50_hours"] == 6.0


_PHASES = {
    "outage_phase_voltage_1": "sensor.test_l1",
    "outage_phase_voltage_2": "sensor.test_l2",
    "outage_phase_voltage_3": "sensor.test_l3",
}
_PHASE_MAP = {
    "phase_1": "sensor.test_l1",
    "phase_2": "sensor.test_l2",
    "phase_3": "sensor.test_l3",
}


def _seed_options(hass: HomeAssistant, entry: MockConfigEntry, **extra: Any) -> dict:
    options = {
        **entry.options,
        "emergency_reserve_enabled": True,
        "emergency_reserve_target_winter": 0.4,
        "emergency_latitude": 52.1,
        "battery_discharge_cutoff_percent": 10,
        "inverter_cutoff_soc": 10,
        "tariff_rules_unrelated": "keep",
        **extra,
    }
    hass.config_entries.async_update_entry(entry, options=options)
    return dict(entry.options)


async def test_outage_priorities_phase_voltages_are_stored_as_mapping(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = _seed_options(hass, setup_integration)
    result = await _priorities_form(
        hass, setup_integration.entry_id, {**_PRIORITIES_FORM, **_PHASES}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["outage_detect_phase_voltages"] == _PHASE_MAP
    assert not set(_PHASES) & set(result["data"])
    rest = {
        k: v
        for k, v in result["data"].items()
        if k not in ("outage_detect_phase_voltages", "value_origin")
    }
    assert {k: v for k, v in rest.items() if k in before} == {
        k: v for k, v in before.items() if k in rest
    }
    assert set(before) <= set(result["data"])


async def test_outage_priorities_other_keys_survive_when_only_phases_change(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = _seed_options(hass, setup_integration)
    result = await _priorities_form(
        hass, setup_integration.entry_id, {**_PRIORITIES_FORM, **_PHASES}
    )
    own = {*_PRIORITIES_FORM, "outage_detect_phase_voltages", "value_origin"}
    assert {k: v for k, v in result["data"].items() if k not in own} == {
        k: v for k, v in before.items() if k not in own
    }


async def test_outage_priorities_all_phases_empty_removes_the_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _seed_options(hass, setup_integration, outage_detect_phase_voltages=_PHASE_MAP)
    result = await _priorities_form(
        hass, setup_integration.entry_id, dict(_PRIORITIES_FORM)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "outage_detect_phase_voltages" not in result["data"]
    assert result["data"]["emergency_reserve_enabled"] is True


@pytest.mark.parametrize(
    "phases",
    [
        {"outage_phase_voltage_1": "sensor.test_l1"},
        {
            "outage_phase_voltage_1": "sensor.test_l1",
            "outage_phase_voltage_3": "sensor.test_l3",
        },
        {
            "outage_phase_voltage_1": "sensor.test_l1",
            "outage_phase_voltage_2": "sensor.test_l1",
            "outage_phase_voltage_3": "sensor.test_l3",
        },
    ],
)
async def test_outage_priorities_incomplete_or_duplicate_phases_are_refused(
    hass: HomeAssistant, setup_integration: MockConfigEntry, phases: dict[str, str]
) -> None:
    before = _seed_options(hass, setup_integration)
    result = await _priorities_form(
        hass, setup_integration.entry_id, {**_PRIORITIES_FORM, **phases}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "phase_voltages_incomplete"}
    assert dict(setup_integration.options) == before


async def test_outage_priorities_form_prefills_the_stored_mapping(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _seed_options(hass, setup_integration, outage_detect_phase_voltages=_PHASE_MAP)
    result = await _priorities_form(hass, setup_integration.entry_id)
    suggested = {
        str(m): (m.description or {}).get("suggested_value")
        for m in result["data_schema"].schema
        if str(m) in _PHASES
    }
    assert suggested == _PHASES


async def test_outage_priorities_stale_value_in_another_field_still_saves(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    _seed_options(
        hass,
        setup_integration,
        outage_protected_extra=["sensor.test_vanished_category"],
    )
    result = await _priorities_form(
        hass, setup_integration.entry_id, {**_PRIORITIES_FORM, **_PHASES}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_outage_priorities_page_has_no_per_target_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _priorities_form(hass, setup_integration.entry_id)
    keys = {str(m) for m in result["data_schema"].schema}
    assert not {k for k in keys if k.startswith("outage_target")}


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
    assert {
        k: v for k, v in result["description_placeholders"].items() if k != "origins"
    } == {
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
    assert {
        k: v for k, v in result["description_placeholders"].items() if k != "origins"
    } == {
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


GRID_REQUIRED_ENTITY_KEYS = (
    CONF_HOUSE_LOAD_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BATTERY_POWER_ENTITY,
)


def _assert_grid_form_errors(result: dict[str, Any], *expected: str) -> None:
    """A rejected grid submission is a form whose errors sit on rendered fields."""
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "grid"
    errors = result["errors"]
    rendered = {str(marker) for marker in result["data_schema"].schema}
    assert set(errors) <= rendered | {"base"}
    for key in expected:
        assert key in errors
    for value in errors.values():
        assert value  # never an empty message


@pytest.mark.parametrize(
    ("page", "key"),
    [
        ("grid", CONF_HOUSE_LOAD_ENTITY),
        ("grid", CONF_GRID_POWER_ENTITY),
        ("battery", CONF_BATTERY_SOC_ENTITY),
        ("battery", CONF_BATTERY_POWER_ENTITY),
    ],
)
@pytest.mark.parametrize("cleared", ["omitted", "empty", "none"])
async def test_clearing_a_required_entity_is_reported_on_that_field(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
    page: str,
    key: str,
    cleared: str,
) -> None:
    """A cleared required entity is reported on its own field, never a bare 400.

    Issue #1717 hypothesis A is PROVEN: ``vol.Required(..., default=current(...))``
    made the schema default ``None`` when nothing is stored, so a cleared field
    failed with "Entity None is neither a valid entity ID ..." on a default the
    user never typed. The defaults are dropped (``suggested_value`` still
    pre-fills), so the rejection now names the field the user cleared.
    """
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    hass.config_entries.async_update_entry(
        setup_integration,
        data={
            k: v
            for k, v in setup_integration.data.items()
            if k not in GRID_REQUIRED_ENTITY_KEYS
        },
        options={
            k: v
            for k, v in setup_integration.options.items()
            if k not in GRID_REQUIRED_ENTITY_KEYS
        },
    )
    result = await open_options(hass, setup_integration.entry_id, page)
    markers = {str(m): m for m in result["data_schema"].schema}
    assert isinstance(markers[key], vol.Required)
    assert markers[key].default is vol.UNDEFINED

    full = options_payload(frank_config_entry.entry_id)
    payload = {k: v for k, v in full.items() if k in SOURCE_PAGES[page]}
    if page == "battery":
        payload = battery_options_payload(**payload)
    if cleared == "omitted":
        payload.pop(key)
    else:
        payload[key] = "" if cleared == "empty" else None
    schema_errors: dict[str, str] | None = None
    try:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], payload
        )
    except InvalidData as err:
        schema_errors = dict(err.schema_errors)
    if schema_errors is not None:
        # The frontend renders schema errors on the field they are keyed to.
        assert schema_errors.get(key), schema_errors
        assert set(schema_errors) <= set(markers)
        return
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == page
    assert result["errors"].get(key)
    assert set(result["errors"]) <= set(markers) | {"base"}


async def test_grid_page_invalid_and_duplicate_entities_show_field_errors(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """Unknown entities and one entity chosen twice stay form errors."""
    result = await open_options(hass, setup_integration.entry_id, "grid")
    payload = grid_page_payload(
        frank_config_entry.entry_id,
        **{CONF_GRID_POWER_ENTITY: "sensor.test_missing"},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    _assert_grid_form_errors(result, CONF_GRID_POWER_ENTITY)

    payload = grid_page_payload(
        frank_config_entry.entry_id,
        **{CONF_GRID_POWER_ENTITY: payload[CONF_HOUSE_LOAD_ENTITY]},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] in (FlowResultType.FORM, FlowResultType.CREATE_ENTRY)
    if result["type"] is FlowResultType.FORM:
        _assert_grid_form_errors(result)


# --- EV prefill: discovery first, legacy name matcher as last resort -------


async def _ev_page_suggestions(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    profile: Any,
    states: dict[str, tuple[str, dict[str, Any]]],
) -> dict[str, Any]:
    from unittest.mock import AsyncMock, patch

    for entity_id, (value, attrs) in states.items():
        hass.states.async_set(entity_id, value, attrs)
    with (
        patch(
            "custom_components.alpha_ems_manager.ems.discovery.reader."
            "async_read_snapshot",
            AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.alpha_ems_manager.ems.discovery.classify."
            "run_classifiers",
            lambda _snapshot: profile,
        ),
    ):
        result = await open_options(hass, entry.entry_id, "ev")
    return {
        key: _sources_suggestion(result, key)
        for key in (CONF_EV_POWER_ENTITY, CONF_EV_SOC_ENTITY)
    }


_LEGACY_POWER = ("0", {"unit_of_measurement": "W", "device_class": "power"})


async def test_ev_discovery_wins_over_the_legacy_detector(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both sources disagree: the discovered charger power is the prefill."""
    from custom_components.alpha_ems_manager.ems.discovery.classify import (
        run_classifiers,
    )
    from tests.ems.discovery.scenarios.builders import (
        SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT,
    )

    profile = run_classifiers(SYNTHETIC_MARKET_PRICE_EV_SNAPSHOT)
    got = await _ev_page_suggestions(
        hass,
        setup_integration,
        profile,
        {"sensor.aaa_car_charging_power": _LEGACY_POWER},
    )
    assert got[CONF_EV_POWER_ENTITY] == "sensor.test_wallbox_power"


async def test_ev_legacy_detector_fills_only_what_discovery_left_empty(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Without discovery the matcher prefills, never stores, never own entities."""
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        InstallationProfile,
    )

    got = await _ev_page_suggestions(
        hass,
        setup_integration,
        InstallationProfile(),
        {
            "sensor.garage_wallbox_power": _LEGACY_POWER,
            "sensor.alpha_ems_ev_charging_power": _LEGACY_POWER,
        },
    )
    assert got[CONF_EV_POWER_ENTITY] == "sensor.garage_wallbox_power"
    assert CONF_EV_POWER_ENTITY not in setup_integration.options


_RESERVE_STATES = [
    pytest.param(False, 60.0, id="reserve-off"),
    pytest.param(True, 20.0, id="reserve-on-not-raised"),
    pytest.param(True, 60.0, id="reserve-on-raised"),
]


@pytest.mark.parametrize(("enabled", "override"), _RESERVE_STATES)
async def test_merged_emergency_page_keeps_reserve_values_and_floor(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    override: float,
) -> None:
    """Saving the merged page changes neither stored reserve value nor floor.

    The effective floor comes from the runtime reading the saved options; with
    the reserve on and raised the higher floor wins.
    """
    from custom_components.alpha_ems_manager.ems.emergency_reserve import (
        runtime as rt,
    )

    from .ems import test_emergency_reserve_runtime as rtt

    original = {
        **setup_integration.options,
        "emergency_reserve_enabled": enabled,
        "emergency_reserve_override_percent": override,
        "emergency_target_normal": 0.3,
        "emergency_target_winter": 0.65,
        "emergency_target_elevated": 0.7,
        "emergency_target_storm": 0.8,
        "emergency_target_announced": 1.0,
    }
    hass.config_entries.async_update_entry(setup_integration, options=original)

    async def floors(options: Mapping[str, Any]) -> tuple[Any, ...]:
        rtt._use(monkeypatch, rtt._Source())
        coord = rtt._coord(dict(options))
        out = await rt.EmergencyReserveRuntime().async_prepare(
            coord, dict(options), rtt.NOW, rtt._inputs(min_soc=40.0)
        )
        problem = out.problem
        return (
            problem.emergency_floor_frac,
            problem.recovery_floor_frac,
            problem.recovery_grid_charge_kwh,
        )

    before = await floors(original)
    result = await _emergency_form(hass, setup_integration.entry_id)
    # The browser posts the suggested value back; an emptied field clears it.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "emergency_reserve_enabled": enabled,
            "emergency_reserve_override_percent": override,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    saved = dict(result["data"])
    assert saved["emergency_reserve_enabled"] is enabled
    assert saved["emergency_reserve_override_percent"] == override
    assert await floors(saved) == before
    if enabled and override > 40.0:
        # Raised: the reserve floor (60 %) beats the 40 % minimum SoC.
        # (planned as its rounded write floor, 61 %)
        assert max(before[0]) == pytest.approx(0.61)
    elif enabled:
        assert before[0] is None or max(before[0]) == pytest.approx(0.41)


async def test_merged_emergency_page_holds_the_override_and_advanced_does_not(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    emergency = await _emergency_form(hass, setup_integration.entry_id)
    assert "emergency_reserve_override_percent" in {
        str(m) for m in emergency["data_schema"].schema
    }
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    advanced = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced"}
    )
    assert "emergency_reserve_override_percent" not in {
        str(m) for m in advanced["data_schema"].schema
    }


async def test_value_origin_is_recorded_on_save_and_shown(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A discovered value reads 'automatically found'; once saved, 'set by you'."""
    from custom_components.alpha_ems_manager.const import CONF_MAX_EXPORT_KW

    result = await open_options(hass, setup_integration.entry_id, "economics")
    text = result["description_placeholders"]["origins"]
    assert len(text) <= 120
    assert "set by you" not in text

    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, CONF_MAX_EXPORT_KW: 4.5}
    )
    await hass.async_block_till_done()
    record = setup_integration.options["value_origin"]
    assert record[CONF_MAX_EXPORT_KW] == "user"

    result = await open_options(hass, setup_integration.entry_id, "economics")
    shown = result["description_placeholders"]["origins"]
    assert "set by you" in shown
    assert CONF_MAX_EXPORT_KW in shown


async def test_value_origin_is_never_written_for_unsubmitted_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Saving one page records only changed keys of that page; others stay."""
    from custom_components.alpha_ems_manager.const import CONF_MAX_EXPORT_KW

    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "value_origin": {"steering": "auto"},
        },
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    page_keys = {str(m) for m in result["data_schema"].schema}
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, CONF_MAX_EXPORT_KW: 3.0}
    )
    await hass.async_block_till_done()
    record = setup_integration.options["value_origin"]
    assert record["steering"] == "auto"
    assert {k for k, v in record.items() if v == "user"} <= page_keys
    assert record == {**record, "steering": "auto"}


async def test_discovered_entry_shows_as_automatically_found_until_saved(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A suggested, never-stored value is 'automatically found' until saved."""
    for entry in hass.config_entries.async_entries(DOMAIN_FRANK):
        await hass.config_entries.async_remove(entry.entry_id)
    found = MockConfigEntry(domain=DOMAIN_FRANK, title="Frank", unique_id="u0")
    found.add_to_hass(hass)
    data = {k: v for k, v in setup_integration.data.items() if k != CONF_FRANK_ENTRY_ID}
    options = {
        k: v for k, v in setup_integration.options.items() if k != CONF_FRANK_ENTRY_ID
    }
    hass.config_entries.async_update_entry(
        setup_integration, data=data, options=options
    )

    result = await open_options(hass, setup_integration.entry_id, "grid")
    assert _sources_suggestion(result, CONF_FRANK_ENTRY_ID) == found.entry_id
    shown = result["description_placeholders"]["origins"]
    assert f"automatically found: {CONF_FRANK_ENTRY_ID}" in shown
    assert len(shown) <= 120

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], grid_page_payload(found.entry_id)
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["value_origin"][CONF_FRANK_ENTRY_ID] == "user"
    result = await open_options(hass, setup_integration.entry_id, "grid")
    assert "set by you: " in result["description_placeholders"]["origins"]


async def _control_mode_page(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control_mode"}
    )


async def test_control_mode_page_save_keeps_outage_automatic_control_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "outage_automatic_control": False},
    )
    await hass.async_block_till_done()
    page = await _control_mode_page(hass, setup_integration.entry_id)
    assert page["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        page["flow_id"],
        {
            "control_mode": "active",
            "permit_battery": True,
            "permit_ev": False,
            "permit_boiler": False,
            "permit_airco": True,
            "permit_pv_curtail": False,
            "airco_devices": ["dev1", "dev2"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = setup_integration.options
    assert options["outage_automatic_control"] is False
    assert options["control_mode"] == "active"
    assert options["permit_battery"] is True
    assert options["airco_devices"] == ["dev1", "dev2"]


async def test_control_mode_page_defaults_are_all_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    page = await _control_mode_page(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["control_mode"] == "off"
    assert not any(v for k, v in defaults.items() if k.startswith("permit_"))


def _battery_markers(result: dict[str, Any]) -> dict[str, Any]:
    return {str(m): m for m in result["data_schema"].schema}


async def test_battery_page_hides_the_minimum_soc_while_the_reserve_is_on(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank_config_entry: MockConfigEntry,
) -> None:
    """Reserve ON: no field, saves without it, the stored minimum survives."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_BATTERY_MIN_SOC_PERCENT: 35.0,
            "emergency_reserve_enabled": True,
        },
    )
    result = await open_options(hass, setup_integration.entry_id, "battery")
    assert CONF_BATTERY_MIN_SOC_PERCENT not in _battery_markers(result)

    full = options_payload(frank_config_entry.entry_id)
    payload = {k: v for k, v in full.items() if k in SOURCE_PAGES["battery"]}
    payload = battery_options_payload(**payload)
    payload.pop(CONF_BATTERY_MIN_SOC_PERCENT)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BATTERY_MIN_SOC_PERCENT] == 35.0
    assert result["data"]["emergency_reserve_enabled"] is True

    # Reserve OFF again: the field returns with the earlier value, validated.
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "emergency_reserve_enabled": False},
    )
    result = await open_options(hass, setup_integration.entry_id, "battery")
    marker = _battery_markers(result)[CONF_BATTERY_MIN_SOC_PERCENT]
    assert marker.default() == 35.0
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**payload, CONF_BATTERY_MIN_SOC_PERCENT: 100.0},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"][CONF_BATTERY_MIN_SOC_PERCENT] == "min_soc_not_below_max"


async def test_battery_page_shows_the_minimum_soc_with_the_reserve_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Reserve OFF (the default): the field is shown as before."""
    result = await open_options(hass, setup_integration.entry_id, "battery")
    assert CONF_BATTERY_MIN_SOC_PERCENT in _battery_markers(result)


def test_validate_battery_skips_an_absent_minimum() -> None:
    """The ceiling check applies only when the field was submitted."""
    from custom_components.alpha_ems_manager.config_flow import _validate_battery

    assert _validate_battery({}) == {}
    assert _validate_battery({CONF_BATTERY_MIN_SOC_PERCENT: 100.0})


_INVESTMENT_KEYS = (
    "battery_investment_eur",
    "boiler_investment_eur",
    "pv_investment_eur",
    "heat_pump_investment_eur",
)


async def test_economics_has_the_optional_investment_fields_after_the_date(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The three new amounts are optional, have no default and follow the date."""
    result = await open_options(hass, setup_integration.entry_id, "economics")
    markers = {str(m): m for m in result["data_schema"].schema}
    order = list(markers)
    date_at = order.index("battery_investment_date")
    assert order[date_at + 1 : date_at + 4] == [
        "boiler_investment_eur",
        "pv_investment_eur",
        "heat_pump_investment_eur",
    ]
    for key in order[date_at + 1 : date_at + 4]:
        assert isinstance(markers[key], vol.Optional)
        assert markers[key].default is vol.UNDEFINED


@pytest.mark.parametrize("key", _INVESTMENT_KEYS)
@pytest.mark.parametrize(
    ("amount", "accepted"),
    [
        (0.0, True),
        (1.0, True),
        (12345.0, True),
        (1_000_000.0, True),
        (-1.0, False),
        (1_000_000.5, False),
    ],
)
async def test_investment_amount_bounds_for_all_four_devices(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    key: str,
    amount: float,
    accepted: bool,
) -> None:
    """[0, 1,000,000] EUR is accepted and stored unchanged; outside is rejected."""
    result = await open_options(hass, setup_integration.entry_id, "economics")
    schema = result["data_schema"]
    defaults = {
        str(m): m.default() for m in schema.schema if m.default is not vol.UNDEFINED
    }
    if not accepted:
        with pytest.raises(vol.Invalid):
            schema({**defaults, key: amount})
        return
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, key: amount}
    )
    await hass.async_block_till_done()
    assert setup_integration.options[key] == amount


async def test_an_emptied_investment_field_is_removed_not_zeroed(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Saving with a field empty drops a previously stored amount."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "boiler_investment_eur": 111.0,
            "pv_investment_eur": 222.0,
            "heat_pump_investment_eur": 333.0,
        },
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **defaults,
            "pv_investment_eur": 222.0,
            "clear_boiler_investment_eur": True,
            "clear_heat_pump_investment_eur": True,
        },
    )
    await hass.async_block_till_done()
    options = setup_integration.options
    assert options["pv_investment_eur"] == 222.0
    assert "boiler_investment_eur" not in options
    assert "heat_pump_investment_eur" not in options


async def test_clear_pv_investment_removes_only_the_pv_amount(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The clear tickbox drops the PV amount and keeps the other amounts."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "boiler_investment_eur": 111.0,
            "pv_investment_eur": 222.0,
            "heat_pump_investment_eur": 333.0,
        },
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **defaults,
            "boiler_investment_eur": 111.0,
            "heat_pump_investment_eur": 333.0,
            "clear_pv_investment_eur": True,
        },
    )
    await hass.async_block_till_done()
    options = setup_integration.options
    assert "pv_investment_eur" not in options
    assert options["boiler_investment_eur"] == 111.0
    assert options["heat_pump_investment_eur"] == 333.0


_BATTERY_ECONOMICS_VALUES = {
    "battery_investment_eur": 4000.0,
    "battery_subsidy_eur": 500.0,
    "other_one_time_credit_eur": 100.0,
    "battery_investment_date": "2024-03-01",
}


async def _submit_economics(
    hass: HomeAssistant, entry: MockConfigEntry, overrides: dict
) -> None:
    result = await open_options(hass, entry.entry_id, "economics")
    defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, **overrides}
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize("key", tuple(_BATTERY_ECONOMICS_VALUES))
async def test_an_emptied_battery_economics_field_is_removed_alone(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    """Emptying one battery economics field drops it; the others stay as submitted."""
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            **_BATTERY_ECONOMICS_VALUES,
            "boiler_investment_eur": 111.0,
            "allow_battery_export": True,
        },
    )
    control_mode = setup_integration.options.get("control_mode")
    submitted = {k: v for k, v in _BATTERY_ECONOMICS_VALUES.items() if k != key}
    await _submit_economics(
        hass,
        setup_integration,
        {
            **submitted,
            "boiler_investment_eur": 111.0,
            f"clear_{key}": True,
        },
    )
    options = setup_integration.options
    assert key not in options
    for other, value in submitted.items():
        assert options[other] == value
    assert options["boiler_investment_eur"] == 111.0
    assert options.get("control_mode") == control_mode
    assert options["allow_battery_export"] is True


async def test_battery_economics_values_are_kept_and_updated_including_zero(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Present values are stored, a 0.0 amount and a date included."""
    await _submit_economics(hass, setup_integration, _BATTERY_ECONOMICS_VALUES)
    for key, value in _BATTERY_ECONOMICS_VALUES.items():
        assert setup_integration.options[key] == value
    updated = {
        "battery_investment_eur": 0.0,
        "battery_subsidy_eur": 0.0,
        "other_one_time_credit_eur": 0.0,
        "battery_investment_date": "2025-01-15",
    }
    await _submit_economics(hass, setup_integration, updated)
    for key, value in updated.items():
        assert setup_integration.options[key] == value


async def test_config_dataclass_exposes_none_for_absent_investments(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Absent amounts are None on the config, never 0."""
    config = setup_integration.runtime_data.config
    assert config.boiler_investment_eur is None
    assert config.pv_investment_eur is None
    assert config.heat_pump_investment_eur is None


async def test_options_advanced_probe_fields_serialise_and_submit_defaults(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The probe hub and unit are empty by default, serialise and submit cleanly."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, "keep_me": "x"}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    hub = next(f for f in fields if f["name"] == "probe_hub")
    unit = next(f for f in fields if f["name"] == "probe_unit")
    assert hub["default"] == ""
    assert unit["default"] == 1
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["probe_hub"] == ""
    assert setup_integration.options["probe_unit"] == 1
    assert setup_integration.options["keep_me"] == "x"


async def test_advanced_probe_interval_field_and_clamped_prefill(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    import voluptuous as vol
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv

    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    field = next(f for f in fields if f["name"] == "probe_interval")
    assert field["default"] == 900
    schema = result["data_schema"]
    for bad in (59, 901):
        try:
            schema({"probe_interval": bad})
        except vol.Invalid:
            pass
        else:
            raise AssertionError(bad)
    assert schema({"probe_interval": 60})["probe_interval"] == 60

    for stored, expected in ((30, 60), (3600, 900)):
        hass.config_entries.async_update_entry(
            setup_integration,
            options={**setup_integration.options, "probe_interval": stored},
        )
        result = await open_options(hass, setup_integration.entry_id, "advanced")
        fields = voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
        assert (
            next(f for f in fields if f["name"] == "probe_interval")["default"]
            == expected
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["probe_interval"] == expected


@pytest.mark.parametrize(
    "stored", [{}, {"hold_value_worthy": None}, {"hold_value_worthy": True}]
)
async def test_options_advanced_hold_value_worthy_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "hold_value_worthy")
    expected = stored.get("hold_value_worthy") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["hold_value_worthy"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"hold_value_worthy": not expected}
    )
    assert setup_integration.options["hold_value_worthy"] is (not expected)


@pytest.mark.parametrize(
    "stored",
    [{}, {"grid_margin_single_count": None}, {"grid_margin_single_count": True}],
)
async def test_options_advanced_grid_margin_single_count_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "grid_margin_single_count")
    expected = stored.get("grid_margin_single_count") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["grid_margin_single_count"] is expected


@pytest.mark.parametrize(
    "stored",
    [{}, {"pv_charge_surplus_only": None}, {"pv_charge_surplus_only": True}],
)
async def test_options_advanced_pv_charge_surplus_only_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "pv_charge_surplus_only")
    expected = stored.get("pv_charge_surplus_only") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["pv_charge_surplus_only"] is expected


@pytest.mark.parametrize(
    "stored",
    [{}, {"financial_hold_hysteresis": False}],
)
async def test_options_advanced_financial_hold_hysteresis_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to True, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "financial_hold_hysteresis")
    expected = stored.get("financial_hold_hysteresis", True) is not False
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_hold_hysteresis"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"financial_hold_hysteresis": not expected}
    )
    assert setup_integration.options["financial_hold_hysteresis"] is (not expected)


@pytest.mark.parametrize(
    "stored", [{}, {"hold_value_cumulative": None}, {"hold_value_cumulative": True}]
)
async def test_options_advanced_hold_value_cumulative_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "hold_value_cumulative")
    expected = stored.get("hold_value_cumulative") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["hold_value_cumulative"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"hold_value_cumulative": not expected}
    )
    assert setup_integration.options["hold_value_cumulative"] is (not expected)


@pytest.mark.parametrize(
    "stored",
    [{}, {"terminal_outlook_net_load": None}, {"terminal_outlook_net_load": True}],
)
async def test_options_advanced_terminal_outlook_net_load_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "terminal_outlook_net_load")
    expected = stored.get("terminal_outlook_net_load") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["terminal_outlook_net_load"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"terminal_outlook_net_load": not expected}
    )
    assert setup_integration.options["terminal_outlook_net_load"] is (not expected)


@pytest.mark.parametrize(
    "stored", [{}, {"terminal_daytype_shadow": None}, {"terminal_daytype_shadow": True}]
)
async def test_options_advanced_terminal_daytype_shadow_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "terminal_daytype_shadow")
    expected = stored.get("terminal_daytype_shadow") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["terminal_daytype_shadow"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"terminal_daytype_shadow": not expected}
    )
    assert setup_integration.options["terminal_daytype_shadow"] is (not expected)


@pytest.mark.parametrize(
    "stored", [{}, {"estimated_price_cap": None}, {"estimated_price_cap": True}]
)
async def test_options_advanced_estimated_price_cap_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "estimated_price_cap")
    expected = stored.get("estimated_price_cap") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["estimated_price_cap"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"estimated_price_cap": not expected}
    )
    assert setup_integration.options["estimated_price_cap"] is (not expected)


async def test_options_advanced_untouched_submit_adds_only_estimated_price_cap(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """An untouched advanced submit freezes only form fields, new key is False."""
    from tests.test_translations import EXPECTED_OPTIONS_FIELDS

    before = dict(setup_integration.options)
    assert "estimated_price_cap" not in before
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    added = set(setup_integration.options) - set(before)
    form_before_change = set(EXPECTED_OPTIONS_FIELDS["advanced"]) - {
        "estimated_price_cap"
    }
    assert setup_integration.options["estimated_price_cap"] is False
    assert added - {"estimated_price_cap"} <= form_before_change
    assert "estimated_price_cap" in added


@pytest.mark.parametrize(
    "stored", [{}, {"tolerate_role_gaps": None}, {"tolerate_role_gaps": True}]
)
async def test_options_advanced_tolerate_role_gaps_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "tolerate_role_gaps")
    expected = stored.get("tolerate_role_gaps") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["tolerate_role_gaps"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"tolerate_role_gaps": not expected}
    )
    assert setup_integration.options["tolerate_role_gaps"] is (not expected)


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"reserve_slot_requires_grid_charge": None},
        {"reserve_slot_requires_grid_charge": True},
    ],
)
async def test_options_advanced_reserve_slot_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "reserve_slot_requires_grid_charge")
    expected = stored.get("reserve_slot_requires_grid_charge") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["reserve_slot_requires_grid_charge"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"reserve_slot_requires_grid_charge": not expected}
    )
    assert setup_integration.options["reserve_slot_requires_grid_charge"] is (
        not expected
    )


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"release_last_slot_without_night_charge": None},
        {"release_last_slot_without_night_charge": True},
    ],
)
async def test_options_advanced_release_last_slot_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(
        f for f in fields if f["name"] == "release_last_slot_without_night_charge"
    )
    expected = stored.get("release_last_slot_without_night_charge") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (
        setup_integration.options["release_last_slot_without_night_charge"] is expected
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"release_last_slot_without_night_charge": not expected}
    )
    assert setup_integration.options["release_last_slot_without_night_charge"] is (
        not expected
    )


@pytest.mark.parametrize(
    "stored", [{}, {"holiday_period_day_type": None}, {"holiday_period_day_type": True}]
)
async def test_options_advanced_holiday_period_day_type_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The option defaults to False, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "holiday_period_day_type")
    expected = stored.get("holiday_period_day_type") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["holiday_period_day_type"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period_day_type": not expected}
    )
    assert setup_integration.options["holiday_period_day_type"] is (not expected)


@pytest.mark.parametrize(
    "stored",
    [{}, {"write_budget_constraint": None}, {"write_budget_constraint": True}],
)
async def test_options_advanced_write_budget_constraint_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """Default off, serialises like the frontend (no vol.UNDEFINED) and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.const import (
        DEFAULT_WRITE_BUDGET_CONSTRAINT,
    )

    assert DEFAULT_WRITE_BUDGET_CONSTRAINT is False
    # A fresh entry has the option off (nothing switched it on).
    assert not setup_integration.options.get("write_budget_constraint", False)
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "write_budget_constraint")
    expected = stored.get("write_budget_constraint") is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["write_budget_constraint"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"write_budget_constraint": not expected}
    )
    assert setup_integration.options["write_budget_constraint"] is (not expected)


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"planner_cap_rows_on_achievable_power": None},
        {"planner_cap_rows_on_achievable_power": True},
    ],
)
async def test_options_advanced_planner_cap_option_serialises_and_submits(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """Default off, serialises like the frontend (no vol.UNDEFINED) and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.const import (
        DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
    )

    assert DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER is True
    # A fresh entry has the option on (new default, #5234).
    assert setup_integration.options.get("planner_cap_rows_on_achievable_power", True)
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(
        f for f in fields if f["name"] == "planner_cap_rows_on_achievable_power"
    )
    expected = stored.get("planner_cap_rows_on_achievable_power", True) is True
    assert field["default"] is expected
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["planner_cap_rows_on_achievable_power"] is expected
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"planner_cap_rows_on_achievable_power": not expected}
    )
    assert setup_integration.options["planner_cap_rows_on_achievable_power"] is (
        not expected
    )


@pytest.mark.parametrize(
    ("stored", "expected_cov"),
    [
        ({}, 0.8),
        ({"regret_issued_min_coverage": "x"}, 0.8),
        ({"regret_issued_min_coverage": 0.2}, 0.5),
    ],
)
async def test_options_advanced_regret_gap_tolerant_serialises_and_submits(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    stored: dict[str, Any],
    expected_cov: float,
) -> None:
    """Default off, bounded coverage, serialises like the frontend and submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    assert not setup_integration.options.get("regret_gap_tolerant_issued", False)
    hass.config_entries.async_update_entry(
        setup_integration, options={**setup_integration.options, **stored}
    )
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    by_name = {f["name"]: f for f in fields}
    assert by_name["regret_gap_tolerant_issued"]["default"] is False
    assert by_name["regret_issued_min_coverage"]["default"] == expected_cov
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["regret_gap_tolerant_issued"] is False
    assert setup_integration.options["regret_issued_min_coverage"] == expected_cov


def test_write_budget_constraint_config_default_is_off() -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    assert SourceConfig.__dataclass_fields__["write_budget_constraint"].default is False


@pytest.mark.parametrize("bad", ["25:99:00", "junk", "2:30pm"])
async def test_the_ev_page_rejects_an_invalid_charge_stop_time(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad: str
) -> None:
    """An unparsable stop time never reaches the stored options."""
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "ev"}
    )
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"ev_charge_stop_time": bad}
        )
    assert setup_integration.options.get("ev_charge_stop_time") != bad


def _battery_page_payload(**overrides: Any) -> dict[str, Any]:
    """Return a full submission of the battery page (sources and figures)."""
    return battery_options_payload(
        **{
            CONF_BATTERY_SOC_ENTITY: BATTERY_SOC,
            CONF_BATTERY_POWER_ENTITY: BATTERY_POWER,
            CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
            **overrides,
        }
    )


async def test_options_battery_inverter_fields_serialise_and_default(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1: the form serialises like the frontend; the AC limit defaults to 10."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    result = await open_options(hass, setup_integration.entry_id, "battery")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    ac = next(f for f in fields if f["name"] == "inverter_ac_max_kw")
    assert ac["default"] == 10.0
    assert ac["selector"]["number"]["min"] == 1
    assert ac["selector"]["number"]["max"] == 10
    model = next(f for f in fields if f["name"] == "inverter_model")
    assert model["description"]["suggested_value"] == "SMILE-G3-T10"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _battery_page_payload()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["inverter_ac_max_kw"] == 10.0


@pytest.mark.parametrize("bad", [0, 0.9, 11, 10.1, -1])
async def test_options_inverter_ac_max_rejects_out_of_range(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad: float
) -> None:
    """AC-1: values outside 1..10 are rejected."""
    result = await open_options(hass, setup_integration.entry_id, "battery")
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], _battery_page_payload(inverter_ac_max_kw=bad)
        )


@pytest.mark.parametrize("good", [1, 6.5, 10])
async def test_options_inverter_ac_max_accepts_bounds(
    hass: HomeAssistant, setup_integration: MockConfigEntry, good: float
) -> None:
    """AC-1: 1 and 10 (and between) are stored, with the display model."""
    result = await open_options(hass, setup_integration.entry_id, "battery")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _battery_page_payload(inverter_ac_max_kw=good, inverter_model="Foo"),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["inverter_ac_max_kw"] == good
    assert setup_integration.options["inverter_model"] == "Foo"


async def test_inverter_ac_max_reaches_the_coordinator_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-3: stored value is read; a missing or cleared key yields 10.0."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k not in ("inverter_ac_max_kw", "inverter_model")
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    cfg = SourceConfig.from_entry(setup_integration)
    assert cfg.inverter_ac_max_kw == 10.0
    assert cfg.inverter_model == "SMILE-G3-T10"
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**options, "inverter_ac_max_kw": None, "inverter_model": None},
    )
    assert SourceConfig.from_entry(setup_integration).inverter_ac_max_kw == 10.0
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**options, "inverter_ac_max_kw": 7.5, "inverter_model": "Z"},
    )
    cfg = SourceConfig.from_entry(setup_integration)
    assert (cfg.inverter_ac_max_kw, cfg.inverter_model) == (7.5, "Z")


async def test_execution_single_authority_defaults_on_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default True (D-0513) for an upgraded entry; an explicit False stays off."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_single_authority"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert SourceConfig.from_entry(setup_integration).execution_single_authority is True

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_single_authority"] is True
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_single_authority"] is True

    for value in (False, True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_single_authority": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_single_authority"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_single_authority is value


async def test_execution_stop_on_live_hold_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default False for a fresh and an upgraded entry; the form saves True/False."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_stop_on_live_hold"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_stop_on_live_hold is False
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_stop_on_live_hold"] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_stop_on_live_hold"] is False

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_stop_on_live_hold": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_stop_on_live_hold"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_stop_on_live_hold is value


async def test_execution_stop_wait_dispatch_inactive_default_on_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """D-0497: default True, also for an upgraded entry; the form saves True/False."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_stop_wait_dispatch_inactive"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_stop_wait_dispatch_inactive
        is True
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_stop_wait_dispatch_inactive"] is True
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_stop_wait_dispatch_inactive"] is True

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_stop_wait_dispatch_inactive": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert (
            setup_integration.options["execution_stop_wait_dispatch_inactive"] is value
        )
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_stop_wait_dispatch_inactive is value


async def test_execution_safe_start_order_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default False for a fresh and an upgraded entry; the form saves True/False."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_safe_start_order"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_safe_start_order is False
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_safe_start_order"] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_safe_start_order"] is False

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_safe_start_order": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_safe_start_order"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_safe_start_order is value


def test_execution_safe_start_order_is_read_only_by_from_entry() -> None:
    """from_entry plus one reader: the gated hold arm (default off).

    The only attribute read is inside ``_async_arm_hold_after_stop`` (merged with
    the safe start order, #4697), whose first statement returns unless the
    default-off option ``execution_hold_after_charge_stop`` is on.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).parent.parent / "custom_components"
    readers = []
    for path in (root / "alpha_ems_manager").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.AsyncFunctionDef | ast.FunctionDef):
                continue
            if any(
                isinstance(n, ast.Attribute) and n.attr == "execution_safe_start_order"
                for n in ast.walk(fn)
            ):
                readers.append((path.name, fn.name, ast.unparse(fn.body[1])))
    assert [r[:2] for r in readers] == [
        ("coordinator.py", "_async_arm_hold_after_stop")
    ]
    assert "execution_hold_after_charge_stop is not True" in readers[0][2]


def test_execution_safe_start_order_source_config_wiring() -> None:
    """Missing key gives False; the stored True is read; the default is off."""
    from custom_components.alpha_ems_manager.const import (
        CONF_EXECUTION_SAFE_START_ORDER,
        DEFAULT_EXECUTION_SAFE_START_ORDER,
    )
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    assert DEFAULT_EXECUTION_SAFE_START_ORDER is False
    assert CONF_EXECUTION_SAFE_START_ORDER == "execution_safe_start_order"
    for stored, expected in ((True, True), (False, False), (None, False)):
        entry = MockConfigEntry(
            domain="alpha_ems_manager",
            data={},
            options={CONF_EXECUTION_SAFE_START_ORDER: stored},
        )
        assert SourceConfig.from_entry(entry).execution_safe_start_order is expected
    entry = MockConfigEntry(domain="alpha_ems_manager", data={}, options={})
    assert SourceConfig.from_entry(entry).execution_safe_start_order is False


async def test_execution_post_stop_peak_shadow_default_on_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """D-0497: default True, also for an upgraded entry; the form saves True/False."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_post_stop_peak_shadow"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_post_stop_peak_shadow
        is True
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_post_stop_peak_shadow"] is True
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_post_stop_peak_shadow"] is True

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_post_stop_peak_shadow": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_post_stop_peak_shadow"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_post_stop_peak_shadow is value


async def test_execution_hold_after_charge_stop_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#4693: default False for a fresh and an upgraded entry; the form saves it."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_hold_after_charge_stop"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_hold_after_charge_stop
        is False
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    keys = [str(k) for k in page["data_schema"].schema]
    assert (
        keys.index("execution_hold_after_charge_stop")
        == keys.index("execution_post_stop_peak_shadow") + 1
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_hold_after_charge_stop"] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_hold_after_charge_stop"] is False

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_hold_after_charge_stop": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_hold_after_charge_stop"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_hold_after_charge_stop is value


async def test_export_running_quarter_row_defaults_on_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#4940: absent reads on for an upgraded entry; the form saves both values."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "export_running_quarter_row"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert SourceConfig.from_entry(setup_integration).export_running_quarter_row is True

    page = await _control_mode_page(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["export_running_quarter_row"] is True
    for value in (False, True):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"export_running_quarter_row": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["export_running_quarter_row"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.export_running_quarter_row is value


async def test_execution_open_row_refresh_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """#4870: default False for a fresh and an upgraded entry; the form saves it."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "execution_open_row_refresh"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).execution_open_row_refresh is False
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["execution_open_row_refresh"] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["execution_open_row_refresh"] is False

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"execution_open_row_refresh": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["execution_open_row_refresh"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.execution_open_row_refresh is value


async def test_open_row_after_campaign_boundary_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Absent equals False; a default load writes no key; the form saves it."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    key = "open_row_after_campaign_boundary"
    options = {k: v for k, v in setup_integration.options.items() if k != key}
    hass.config_entries.async_update_entry(setup_integration, options=options)
    absent = SourceConfig.from_entry(setup_integration)
    assert absent.open_row_after_campaign_boundary is False
    assert key not in setup_integration.options
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, key: False}
    )
    assert SourceConfig.from_entry(setup_integration) == absent

    page = await _control_mode_page(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[key] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[key] is False


async def test_plan_quarter_start_soc_anchor_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default False for a fresh and an upgraded entry; the form saves True/False."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    # Upgraded install: the key is absent from the stored options.
    options = {
        k: v
        for k, v in setup_integration.options.items()
        if k != "plan_quarter_start_soc_anchor"
    }
    hass.config_entries.async_update_entry(setup_integration, options=options)
    assert (
        SourceConfig.from_entry(setup_integration).plan_quarter_start_soc_anchor
        is False
    )

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults["plan_quarter_start_soc_anchor"] is False
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["plan_quarter_start_soc_anchor"] is False

    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"plan_quarter_start_soc_anchor": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["plan_quarter_start_soc_anchor"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.plan_quarter_start_soc_anchor is value


async def test_plan_charge_keep_min_price_advantage_defaults_off_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Default 0.0 for an upgraded entry; the serialised form saves a value (#4669)."""
    from types import SimpleNamespace

    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems_bridge import entry_options

    key = "plan_charge_keep_min_price_advantage"
    options = {k: v for k, v in setup_integration.options.items() if k != key}
    hass.config_entries.async_update_entry(setup_integration, options=options)
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.non_steerable_source = ems_runner.LiveSelector()
    runner._share_keep_option(entry_options(SimpleNamespace(entry=setup_integration)))
    assert runner.non_steerable_source.keep_min_price_advantage == 0.0

    page = await _control_mode_page(hass, setup_integration.entry_id)
    json_dumps(
        voluptuous_serialize.convert(
            page["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[key] == 0.0
    result = await hass.config_entries.options.async_configure(page["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[key] == 0.0

    page = await _control_mode_page(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {key: 0.005}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[key] == 0.005
    runner._share_keep_option(entry_options(SimpleNamespace(entry=setup_integration)))
    assert runner.non_steerable_source.keep_min_price_advantage == 0.005


async def test_deadman_review_after_stop_guard_defaults_on_and_round_trips(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    page = await _control_mode_page(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in page["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    assert defaults["deadman_review_after_stop_guard"] is True
    for value in (True, False):
        page = await _control_mode_page(hass, setup_integration.entry_id)
        result = await hass.config_entries.options.async_configure(
            page["flow_id"], {"deadman_review_after_stop_guard": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert setup_integration.options["deadman_review_after_stop_guard"] is value
        cfg = SourceConfig.from_entry(setup_integration)
        assert cfg.deadman_review_after_stop_guard is value


async def test_control_mode_page_serialises_boiler_release_option(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The gate-close release option (#4907): default off, stored None survives."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "boiler_release_on_gate_close": None},
    )
    await hass.async_block_till_done()
    page = await _control_mode_page(hass, setup_integration.entry_id)
    fields = voluptuous_serialize.convert(
        page["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "boiler_release_on_gate_close")
    assert field["default"] is False
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {f["name"]: f["default"] for f in fields if "default" in f}
    )
    assert not result.get("errors")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["boiler_release_on_gate_close"] is False


@pytest.mark.parametrize("stored", [{}, {"financial_hold_between_charges": True}])
async def test_options_economics_hold_between_charges_defaults_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """#5058: the option serialises, defaults to on (also when absent), submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("financial_hold_between_charges", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    config = SourceConfig.from_entry(setup_integration)
    assert config.financial_hold_between_charges is True
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    names = [f["name"] for f in fields]
    assert names.index("financial_hold_between_charges") == (
        names.index("dwell_run_shift") + 1
    )
    field = next(f for f in fields if f["name"] == "financial_hold_between_charges")
    assert field["default"] is True
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_hold_between_charges"] is True


async def test_options_economics_hold_between_charges_stored_false_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored False reaches the coordinator config and survives a submit."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "financial_hold_between_charges": False},
    )
    assert (
        SourceConfig.from_entry(setup_integration).financial_hold_between_charges
        is False
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_hold_between_charges"] is False


@pytest.mark.parametrize("stored", [{}, {"financial_cap_reserve_at_soc": True}])
async def test_options_economics_cap_reserve_at_soc_defaults_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """#5361: the option serialises, defaults to on (also when absent), submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("financial_cap_reserve_at_soc", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    assert SourceConfig.from_entry(setup_integration).financial_cap_reserve_at_soc
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "financial_cap_reserve_at_soc")
    assert field["default"] is True
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_cap_reserve_at_soc"] is True


async def test_options_economics_cap_reserve_at_soc_stored_false_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored False reaches the coordinator config and survives a submit."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "financial_cap_reserve_at_soc": False},
    )
    assert (
        SourceConfig.from_entry(setup_integration).financial_cap_reserve_at_soc is False
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_cap_reserve_at_soc"] is False


@pytest.mark.parametrize("stored", [{}, {"financial_hold_slot_protection": True}])
async def test_options_economics_hold_slot_protection_defaults_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """#5363: the option serialises, defaults to on (also when absent), submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("financial_hold_slot_protection", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    assert SourceConfig.from_entry(setup_integration).financial_hold_slot_protection
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "financial_hold_slot_protection")
    assert field["default"] is True
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_hold_slot_protection"] is True


async def test_options_economics_hold_slot_protection_stored_false_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored False reaches the coordinator config and survives a submit."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "financial_hold_slot_protection": False},
    )
    assert (
        SourceConfig.from_entry(setup_integration).financial_hold_slot_protection
        is False
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_hold_slot_protection"] is False


@pytest.mark.parametrize("stored", [{}, {"financial_raise_min_benefit_floor": False}])
async def test_options_economics_raise_min_benefit_floor_defaults_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """#5400: the option serialises, defaults to off (also when absent), submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("financial_raise_min_benefit_floor", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    assert (
        SourceConfig.from_entry(setup_integration).financial_raise_min_benefit_floor
        is False
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "financial_raise_min_benefit_floor")
    assert field["default"] is False
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_raise_min_benefit_floor"] is False


async def test_options_economics_raise_min_benefit_floor_stored_true_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A stored True reaches the coordinator config and survives a submit."""
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "financial_raise_min_benefit_floor": True,
        },
    )
    assert (
        SourceConfig.from_entry(setup_integration).financial_raise_min_benefit_floor
        is True
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_raise_min_benefit_floor"] is True


@pytest.mark.parametrize("stored", [{}, {"financial_keep_adjacent_hold": False}])
async def test_options_economics_keep_adjacent_hold_defaults_off(
    hass: HomeAssistant, setup_integration: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """#5387: the option serialises, defaults to off (also when absent), submits."""
    import voluptuous_serialize
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.json import json_dumps

    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    options = {**setup_integration.options}
    options.pop("financial_keep_adjacent_hold", None)
    hass.config_entries.async_update_entry(
        setup_integration, options={**options, **stored}
    )
    assert SourceConfig.from_entry(setup_integration).financial_keep_adjacent_hold is (
        False
    )
    result = await open_options(hass, setup_integration.entry_id, "economics")
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    field = next(f for f in fields if f["name"] == "financial_keep_adjacent_hold")
    assert field["default"] is False
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["financial_keep_adjacent_hold"] is False
