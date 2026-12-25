"""Options flow: category menu, relevance filter and one page per field."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    ADVANCED_MENU_STEPS,
    OPTIONS_CATEGORIES,
    _stored_categories,
    options_menu_steps,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_SOC_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
)
from custom_components.alpha_ems_manager.setup_profile import (
    InstallationProfile,
    ProfileItem,
    set_profile_provider,
)

SOURCES = ["battery", "grid", "solar"]
ALWAYS = [
    "climate_automation",
    "supplier",
    "economics",
    "control_mode",
    "preferences",
    "advanced_menu",
]


def _profile(*categories: str) -> InstallationProfile:
    return InstallationProfile(
        items=tuple(ProfileItem(c, "present", True, 1.0, "test") for c in categories)
    )


async def _menu(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    assert result["type"] is FlowResultType.MENU
    return result


#: ``rooms`` (#3957) is a sub-menu behind the advanced menu, not a form: its
#: add and settings entries open forms directly; edit and remove need a stored
#: room and fall back to the rooms menu without one.
ROOMS_MENU = ["room_add", "room_edit", "room_remove", "room_settings"]
ROOM_FORMS = ["room_add", "room_settings"]
ADVANCED_FORMS = [s for s in ADVANCED_MENU_STEPS if s != "rooms"]


def _expand(steps: list[str]) -> list[str]:
    """Replace the advanced menu entry by the pages behind it."""
    return [
        s
        for step in steps
        for s in (
            [*ADVANCED_FORMS, *ROOM_FORMS] if step == "advanced_menu" else (step,)
        )
    ]


async def _page(hass: HomeAssistant, entry_id: str, step: str) -> dict[str, Any]:
    result = await _menu(hass, entry_id)
    if step in ADVANCED_MENU_STEPS or step in ROOM_FORMS:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
        assert result["type"] is FlowResultType.MENU, result
    if step in ROOM_FORMS:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "rooms"}
        )
        assert result["type"] is FlowResultType.MENU, result
        assert result["menu_options"] == ROOMS_MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM, result
    return result


@pytest.fixture(autouse=True)
def _reset_profile():
    yield
    set_profile_provider(None)


def test_registry_lists_every_step_once() -> None:
    steps = [step for _c, _p, group in OPTIONS_CATEGORIES for step in group]
    assert len(steps) == len(set(steps))
    assert "sources" not in steps


def test_registry_is_the_device_category_skeleton() -> None:
    assert [c for c, _p, _s in OPTIONS_CATEGORIES] == [
        "battery",
        "grid",
        "solar",
        "ev",
        "boiler",
        "airco",
        "climate_automation",
        "supplier",
        "emergency_power",
        "control_mode",
        "preferences",
        "advanced",
    ]
    steps = {step for _c, _p, group in OPTIONS_CATEGORIES for step in group}
    # Every step id of the previous menu is still in the registry.
    assert steps >= {
        "grid",
        "solar",
        "battery",
        "ev",
        "boiler",
        "airco",
        "outage_priorities",
        "emergency",
        "supplier",
        "economics",
        "preferences",
        "advanced_menu",
    }
    assert set(ADVANCED_MENU_STEPS) == {
        "control",
        "energy",
        "advanced",
        "supplier_advanced",
        "control_targets",
        "dashboard_rebuild",
        "rooms",
    }


async def test_every_menu_item_opens_its_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(
        lambda _hass: _profile("grid", "solar", "battery", "ev", "heating", "outage")
    )
    menu = await _menu(hass, setup_integration.entry_id)
    steps = menu["menu_options"]
    assert steps == [s for _c, _p, group in OPTIONS_CATEGORIES for s in group]
    for step in [s for s in steps if s != "advanced_menu"] + ADVANCED_FORMS:
        await _page(hass, setup_integration.entry_id, step)
    for step in ROOM_FORMS:
        await _page(hass, setup_integration.entry_id, step)
    # The rooms entry is a menu; edit and remove need a stored room.
    result = await _menu(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "rooms"}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ROOMS_MENU
    for step in ("room_edit", "room_remove"):
        again = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
        assert again["type"] is FlowResultType.MENU
        assert again["step_id"] == "rooms"


def test_menu_steps_follow_the_profile() -> None:
    assert options_menu_steps([]) == ALWAYS
    assert options_menu_steps(["grid"]) == ["grid", *ALWAYS]
    assert options_menu_steps(["heating"])[:2] == ["boiler", "airco"]
    assert "ev" not in options_menu_steps(["grid", "solar"])
    assert [
        s for s in options_menu_steps(["outage"]) if "outage" in s or s == "emergency"
    ] == [
        "emergency",
        "outage_priorities",
    ]


async def test_menu_shows_only_present_categories_and_advanced(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile("grid", "battery"))
    result = await _menu(hass, setup_integration.entry_id)
    assert result["menu_options"] == [*SOURCES, *ALWAYS]


async def test_an_ev_marked_absent_hides_the_ev_category(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    profile = InstallationProfile(
        items=(
            ProfileItem("grid", "connection_kw", 10.0, 1.0, "test"),
            ProfileItem("ev", "present", False, 1.0, "test"),
        )
    )
    set_profile_provider(lambda _hass: profile)
    result = await _menu(hass, setup_integration.entry_id)
    assert result["menu_options"] == SOURCES + ALWAYS


def _bare_entry(**options: Any) -> MockConfigEntry:
    return MockConfigEntry(domain="alpha_ems_manager", data={}, options=options)


async def test_empty_profile_still_offers_source_pages(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile())
    result = await _menu(hass, setup_integration.entry_id)
    for step in (*SOURCES, "supplier", "preferences", "advanced_menu"):
        assert step in result["menu_options"]


def test_stored_grid_key_with_empty_profile_offers_grid() -> None:
    entry = _bare_entry(**{CONF_GRID_POWER_ENTITY: "sensor.grid"})
    assert "grid" in _stored_categories(entry)
    assert _stored_categories(_bare_entry()) == set()


def test_ev_heating_outage_hidden_without_profile_or_keys() -> None:
    assert not {"ev", "heating", "outage"} & _stored_categories(_bare_entry())
    steps = options_menu_steps({"grid", "solar", "battery"})
    assert not {"ev", "heating", "outage"} & set(steps)
    stored = _stored_categories(_bare_entry(**{CONF_EV_POWER_ENTITY: "sensor.ev"}))
    assert stored == {"ev"}


async def test_discovery_raising_keeps_source_pages(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    def _boom(_hass: HomeAssistant) -> InstallationProfile:
        raise RuntimeError("discovery failed")

    set_profile_provider(_boom)
    result = await _menu(hass, setup_integration.entry_id)
    for step in SOURCES:
        assert step in result["menu_options"]


async def test_a_hidden_category_cannot_be_opened(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile("grid"))
    result = await _menu(hass, setup_integration.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "ev"}
        )


async def test_every_field_is_on_exactly_one_page(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    """Walk every menu entry; no key may be rendered on two pages."""
    menu = await _menu(hass, setup_integration.entry_id)
    seen: dict[str, str] = {}
    for step in _expand(menu["menu_options"]):
        page = await _page(hass, setup_integration.entry_id, step)
        for marker in page["data_schema"].schema:
            key = str(marker)
            assert key not in seen, f"{key} is on both {seen[key]} and {step}"
            seen[key] = step
    assert seen[CONF_HOUSE_LOAD_ENTITY] == "grid"
    assert seen[CONF_GRID_POWER_ENTITY] == "grid"
    assert seen[CONF_PV_POWER_ENTITY] == "solar"
    assert seen[CONF_BATTERY_SOC_ENTITY] == "battery"
    assert seen[CONF_EV_POWER_ENTITY] == "ev"


async def test_stored_values_prefill_unchanged(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    stored = setup_integration.options | setup_integration.data
    expected = {
        "grid": CONF_HOUSE_LOAD_ENTITY,
        "battery": CONF_BATTERY_SOC_ENTITY,
    }
    for step, key in expected.items():
        page = await _page(hass, setup_integration.entry_id, step)
        marker = next(m for m in page["data_schema"].schema if str(m) == key)
        assert marker.description["suggested_value"] == stored[key]


async def test_saving_one_page_keeps_the_other_pages_values(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    before = dict(setup_integration.options)
    page = await _page(hass, setup_integration.entry_id, "ev")
    result = await hass.config_entries.options.async_configure(
        page["flow_id"],
        {
            str(m): m.default()
            for m in page["data_schema"].schema
            if m.default is not vol.UNDEFINED
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The saved page records its own value origins; every other value stays.
    for key, value in before.items():
        if key != "value_origin":
            assert setup_integration.options[key] == value


async def test_ev_entity_equal_to_house_load_is_rejected_on_the_ev_page(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    page = await _page(hass, setup_integration.entry_id, "ev")
    house = (setup_integration.options | setup_integration.data)[CONF_HOUSE_LOAD_ENTITY]
    defaults = {
        str(m): m.default()
        for m in page["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {**defaults, CONF_EV_POWER_ENTITY: house}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_EV_POWER_ENTITY: "ev_entity_same_as_house_load"}


async def test_clearing_the_ev_power_entity_stores_none(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    page = await _page(hass, setup_integration.entry_id, "ev")
    defaults = {
        str(m): m.default()
        for m in page["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    # Absent keeps the stored value; the clear checkbox stores an explicit None.
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], {**defaults, f"clear_{CONF_EV_POWER_ENTITY}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EV_POWER_ENTITY] is None


async def _submit(
    hass: HomeAssistant,
    entry_id: str,
    step: str,
    overrides: dict[str, Any] | None = None,
    *,
    drop: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Open ``step``, submit its defaults plus ``overrides`` and return the result."""
    page = await _page(hass, entry_id, step)
    values = {
        str(m): m.default()
        for m in page["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    for key in drop:
        values.pop(key, None)
    return await hass.config_entries.options.async_configure(
        page["flow_id"], {**values, **(overrides or {})}
    )


async def test_every_existing_setting_stays_reachable(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    """The field move loses nothing: each key of the old forms is on a page."""
    from custom_components.alpha_ems_manager.config_flow import (
        _control_schema,
        _economics_schema,
        _ev_schema,
    )

    seen: set[str] = set()
    menu_steps = (await _menu(hass, setup_integration.entry_id))["menu_options"]
    for step in _expand(menu_steps):
        page = await _page(hass, setup_integration.entry_id, step)
        seen |= {str(m) for m in page["data_schema"].schema}

    def current(key: str, default: Any = None) -> Any:
        return default

    old = {
        str(m)
        for schema in (
            _control_schema(current),
            _economics_schema(current),
            _ev_schema(current, {}),
        )
        for m in schema.schema
    }
    # ``steering`` is now edited through the savings-versus-comfort slider.
    assert old - seen == {"steering"}
    assert "savings_vs_comfort" in seen


async def test_moved_fields_live_on_their_new_page(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    pages = {}
    menu_steps = (await _menu(hass, setup_integration.entry_id))["menu_options"]
    for step in _expand(menu_steps):
        page = await _page(hass, setup_integration.entry_id, step)
        pages[step] = {str(m) for m in page["data_schema"].schema}
    assert "airco_heat_below_c" in pages["airco"]
    assert {"boiler_volume_l", "boiler_t_min_c"} <= pages["boiler"]
    assert {
        "boiler_device",
        "airco_device",
        "ev_charger_device",
        "ev_charger_entity",
        "ev_limit_readback_entity",
        "ev_charge_switch_entity",
        "ev_current_number_entity",
        "ev_power_number_entity",
        "ev_mode_select_entity",
    } == pages["control_targets"]
    assert not {"boiler_device", "airco_device"} & (pages["boiler"] | pages["airco"])
    assert not {"ev_charger_device", "ev_charger_entity"} & pages["ev"]
    assert {"ev_departure_time", "ev_battery_kwh"} <= pages["ev"]
    assert pages["preferences"] == {"savings_vs_comfort"}
    assert "supplier_id" in pages["supplier"]
    assert "tariff_rules_from" not in pages["supplier"]
    assert "energy_tax_eur_kwh" in pages["supplier_advanced"]
    assert not {"energy_tax_eur_kwh", "feed_in_fee_eur_kwh"} & pages["supplier"]
    assert not {"energy_tax_eur_kwh", "feed_in_fee_eur_kwh"} & pages["economics"]
    assert "max_export_kw" in pages["economics"]
    assert not {"airco_heat_below_c", "boiler_t_min_c", "steering"} & pages["control"]
    assert not {"supplier_id", "entsoe_token"} & pages["economics"]
    # Outage priority and its siblings are only on the outage pages.
    assert not {k for k in pages["control"] if k.startswith("outage")}
    assert not {k for k in pages["preferences"] if k.startswith("outage")}


async def test_heating_page_is_hidden_without_heating(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile("grid"))
    assert (
        "boiler" not in (await _menu(hass, setup_integration.entry_id))["menu_options"]
    )
    set_profile_provider(lambda _hass: _profile("grid", "heating"))
    menu = (await _menu(hass, setup_integration.entry_id))["menu_options"]
    assert "boiler" in menu and "airco" in menu


async def test_heating_saves_flat_keys_and_clears_an_entity_by_checkbox(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "weather_entity": "weather.home",
            "boiler_t_min_c": 41,
            "future_option": "keep",
        },
    )
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "airco",
        {
            "airco_heat_below_c": 8,
            "airco_cool_above_c": 24,
            "clear_weather_entity": True,
        },
        drop=("weather_entity",),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert opts["airco_heat_below_c"] == 8
    assert "weather_entity" not in opts  # cleared by its checkbox
    # Another page's values and unknown keys are untouched.
    assert opts["boiler_t_min_c"] == 41
    assert opts["future_option"] == "keep"


async def test_heating_rejects_cooling_below_heating_threshold(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "airco",
        {"airco_heat_below_c": 20, "airco_cool_above_c": 18},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"airco_cool_above_c": "airco_cool_below_heat"}


async def test_control_page_keeps_heating_entities_when_saved(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "weather_entity": "weather.home"},
    )
    result = await _submit(hass, setup_integration.entry_id, "control")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["weather_entity"] == "weather.home"


@pytest.mark.parametrize(("slider", "steering"), [(100, "ems_lp"), (0, "alphaess_own")])
async def test_preferences_maps_the_slider_to_steering(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
    slider: int,
    steering: str,
) -> None:
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "preferences",
        {"savings_vs_comfort": slider},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["steering"] == steering
    assert "savings_vs_comfort" not in setup_integration.options


async def test_boiler_page_rejects_min_above_max(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "boiler",
        {"boiler_t_min_c": 60, "boiler_t_max_c": 45},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}


async def test_preferences_page_and_wizard_share_one_helper(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    from custom_components.alpha_ems_manager.config_flow import _preferences_schema

    page = await _page(hass, setup_integration.entry_id, "preferences")
    shared = _preferences_schema({"battery"})
    assert [str(m) for m in page["data_schema"].schema] == [
        str(m) for m in shared.schema
    ]


async def test_preferences_without_equipment_only_offers_the_slider(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile("grid"))
    page = await _page(hass, setup_integration.entry_id, "preferences")
    assert [str(m) for m in page["data_schema"].schema] == ["savings_vs_comfort"]


async def test_preferences_slider_starts_at_the_stored_steering(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "steering": "alphaess_own"},
    )
    page = await _page(hass, setup_integration.entry_id, "preferences")
    marker = next(
        m for m in page["data_schema"].schema if str(m) == "savings_vs_comfort"
    )
    assert marker.default() == 0


async def test_economics_clears_the_export_limit_and_keeps_supplier_keys(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "max_export_kw": 5.0,
            "supplier_id": "kept",
            "entsoe_token": "token",
        },
    )
    # An absent field keeps its stored value (#2593); only the explicit
    # ``clear_max_export_kw`` flag clears it.
    result = await _submit(
        hass, setup_integration.entry_id, "economics", drop=("max_export_kw",)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options["max_export_kw"] == 5.0
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "economics",
        {"clear_max_export_kw": True},
        drop=("max_export_kw",),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = setup_integration.options
    assert "max_export_kw" not in opts
    assert opts["supplier_id"] == "kept"
    assert opts["entsoe_token"] == "token"


async def test_supplier_page_validates_and_leaves_trading_keys_alone(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    bad = await _submit(
        hass,
        setup_integration.entry_id,
        "supplier_advanced",
        {"tax_reduction_from": "nope"},
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"] == {"base": "invalid_date"}

    before = dict(setup_integration.options)
    result = await _submit(hass, setup_integration.entry_id, "supplier_advanced")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    for key in ("minimum_trade_gain_eur", "max_export_kw", "allow_grid_charging"):
        assert setup_integration.options.get(key) == before.get(key)


async def test_supplier_choice_continues_to_the_terms_step(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    from custom_components.alpha_ems_manager.ems_runtime.registry_notice import (
        async_load_registry,
    )

    profile = (await async_load_registry(hass)).profiles[0]
    result = await _submit(
        hass,
        setup_integration.entry_id,
        "supplier",
        {"supplier_id": profile.supplier_id, "contract_id": profile.contract_id},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "supplier_terms"


async def test_ev_page_defaults_and_saves_match_the_entities(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    full_profile: InstallationProfile,
) -> None:
    """#4036 AC-4: target (percent) and departure time are edited on the EV page."""
    from custom_components.alpha_ems_manager.const import CONF_EV_DEPARTURE_TIME
    from custom_components.alpha_ems_manager.ems.ev.const import CONF_EV_TARGET_SOC

    entry_id = setup_integration.entry_id
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_TARGET_SOC: 0.8,
            CONF_EV_DEPARTURE_TIME: "06:45:00",
        },
    )
    await hass.async_block_till_done()
    page = await _page(hass, entry_id, "ev")
    defaults = {
        str(m): m.default()
        for m in page["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    assert defaults[CONF_EV_TARGET_SOC] == 80.0
    assert defaults[CONF_EV_DEPARTURE_TIME] == "06:45:00"
    hass.config_entries.options.async_abort(page["flow_id"])

    result = await _submit(
        hass,
        entry_id,
        "ev",
        {CONF_EV_TARGET_SOC: 85.0, CONF_EV_DEPARTURE_TIME: "07:30:00"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    from_flow = {
        k: setup_integration.options[k]
        for k in (CONF_EV_TARGET_SOC, CONF_EV_DEPARTURE_TIME)
    }
    assert from_flow == {CONF_EV_TARGET_SOC: 0.85, CONF_EV_DEPARTURE_TIME: "07:30:00"}

    # Move both away, then write the same inputs through the entities.
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_EV_TARGET_SOC: 0.7,
            CONF_EV_DEPARTURE_TIME: "05:00:00",
        },
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.alpha_ems_ev_target_state_of_charge", "value": 85},
        blocking=True,
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        "time",
        "set_value",
        {"entity_id": "time.alpha_ems_ev_departure_time", "time": "07:30:00"},
        blocking=True,
    )
    await hass.async_block_till_done()
    from_entities = {
        k: setup_integration.options[k]
        for k in (CONF_EV_TARGET_SOC, CONF_EV_DEPARTURE_TIME)
    }
    assert from_entities == from_flow
