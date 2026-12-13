"""Options flow: category menu, relevance filter and one page per field."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    OPTIONS_CATEGORIES,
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

ALWAYS = ["economics", "control", "energy"]


def _profile(*categories: str) -> InstallationProfile:
    return InstallationProfile(
        items=tuple(ProfileItem(c, "present", True, 1.0, "test") for c in categories)
    )


async def _menu(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    assert result["type"] is FlowResultType.MENU
    return result


async def _page(hass: HomeAssistant, entry_id: str, step: str) -> dict[str, Any]:
    result = await _menu(hass, entry_id)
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


def test_menu_steps_follow_the_profile() -> None:
    assert options_menu_steps([]) == ALWAYS
    assert options_menu_steps(["grid"]) == ["grid", *ALWAYS]
    assert "ev" not in options_menu_steps(["grid", "solar"])
    assert options_menu_steps(["outage"])[:3] == [
        "outage",
        "outage_priorities",
        "emergency",
    ]


async def test_menu_shows_only_present_categories_and_advanced(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    set_profile_provider(lambda _hass: _profile("grid", "battery"))
    result = await _menu(hass, setup_integration.entry_id)
    assert result["menu_options"] == ["grid", "battery", *ALWAYS]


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
    assert result["menu_options"] == ["grid", *ALWAYS]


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
    for step in menu["menu_options"]:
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
        assert marker.default() == stored[key]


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
    for key, value in before.items():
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
    result = await hass.config_entries.options.async_configure(
        page["flow_id"], defaults
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_EV_POWER_ENTITY] is None
