"""The ``steering`` option: who steers, separate from the control mode."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_STEERING,
    STEERING_OPTIONS,
)
from custom_components.alpha_ems_manager.ems.execution.steering import (
    Steering,
    parse_steering,
)

from .test_config_flow import open_options

SLIDER = "savings_vs_comfort"
SLIDER_FOR = {"ems_lp": 100, "alphaess_own": 0}


def test_values_match_the_option_list() -> None:
    assert tuple(s.value for s in Steering) == STEERING_OPTIONS
    assert "legacy_dp" not in STEERING_OPTIONS
    assert Steering.EMS_LP.value == DEFAULT_STEERING


def test_missing_value_resolves_to_ems_lp() -> None:
    assert parse_steering(None) is Steering.EMS_LP
    assert parse_steering({}.get(CONF_STEERING)) is Steering.EMS_LP


@pytest.mark.parametrize("raw", ["", "nonsense", "EMS_LP", 3, 1.5, [], object()])
def test_unknown_value_resolves_to_ems_lp(raw: Any) -> None:
    assert parse_steering(raw) is Steering.EMS_LP


@pytest.mark.parametrize("steering", list(Steering))
def test_known_values_round_trip(steering: Steering) -> None:
    assert parse_steering(steering.value) is steering
    assert parse_steering(steering) is steering


def _control_default(result: dict[str, Any]) -> Any:
    """Return the steering the preferences slider currently stands for."""
    for marker in result["data_schema"].schema:
        if str(marker) == SLIDER:
            return "ems_lp" if marker.default() >= 50 else "alphaess_own"
    raise AssertionError("steering slider missing from the preferences form")


async def test_menu_lists_the_category_pages(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == [
        "battery",
        "grid",
        "solar",
        "ev",
        "boiler",
        "airco",
        "climate_automation",
        "supplier",
        "economics",
        "emergency",
        "outage_priorities",
        "control_mode",
        "preferences",
        "advanced_menu",
    ]


async def test_fresh_entry_shows_ems_lp(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    # The fixture entry is at minor version 1, so setup migrates it to (2, 5),
    # which adds the defaulted option.
    assert setup_integration.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert setup_integration.options[CONF_STEERING] == DEFAULT_STEERING
    result = await open_options(hass, setup_integration.entry_id, "preferences")
    assert result["step_id"] == "preferences"
    assert _control_default(result) == "ems_lp"


@pytest.mark.parametrize("value", STEERING_OPTIONS)
async def test_each_value_is_saved_and_other_options_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry, value: str
) -> None:
    before = dict(setup_integration.options)
    result = await open_options(hass, setup_integration.entry_id, "preferences")
    form_defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**form_defaults, SLIDER: SLIDER_FOR[value]}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_STEERING] == value
    for key, old in before.items():
        if key in (CONF_STEERING, "value_origin"):
            continue
        assert setup_integration.options[key] == old


async def test_form_shows_the_saved_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_STEERING: "ems_lp"},
    )
    result = await open_options(hass, setup_integration.entry_id, "preferences")
    assert _control_default(result) == "ems_lp"


pytestmark = pytest.mark.usefixtures("full_profile")
