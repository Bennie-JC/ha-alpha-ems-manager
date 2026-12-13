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
    DEFAULT_STEERING,
    STEERING_OPTIONS,
)
from custom_components.alpha_ems_manager.ems.execution.steering import (
    Steering,
    parse_steering,
)

from .test_config_flow import open_options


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
    for marker in result["data_schema"].schema:
        if str(marker) == CONF_STEERING:
            return marker.default()
    raise AssertionError("steering field missing from the control form")


async def test_menu_still_has_the_same_four_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == [
        "grid",
        "solar",
        "battery",
        "ev",
        "ev_vehicle",
        "outage",
        "outage_priorities",
        "emergency",
        "economics",
        "control",
        "energy",
    ]


async def test_fresh_entry_shows_ems_lp(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    # The fixture entry is at minor version 1, so setup migrates it to (2, 5),
    # which adds the defaulted option.
    assert setup_integration.minor_version == 5
    assert setup_integration.options[CONF_STEERING] == DEFAULT_STEERING
    result = await open_options(hass, setup_integration.entry_id, "control")
    assert result["step_id"] == "control"
    assert _control_default(result) == "ems_lp"


@pytest.mark.parametrize("value", STEERING_OPTIONS)
async def test_each_value_is_saved_and_other_options_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry, value: str
) -> None:
    before = dict(setup_integration.options)
    result = await open_options(hass, setup_integration.entry_id, "control")
    form_defaults = {
        str(m): m.default()
        for m in result["data_schema"].schema
        if m.default is not vol.UNDEFINED
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**form_defaults, CONF_STEERING: value}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_STEERING] == value
    for key, old in before.items():
        if key == CONF_STEERING:
            continue
        assert setup_integration.options[key] == old


async def test_form_shows_the_saved_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_STEERING: "ems_lp"},
    )
    result = await open_options(hass, setup_integration.entry_id, "control")
    assert _control_default(result) == "ems_lp"


pytestmark = pytest.mark.usefixtures("full_profile")
