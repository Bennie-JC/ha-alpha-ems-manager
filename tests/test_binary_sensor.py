"""The problem binary sensor (#554). All state is invented.

Each condition alone turns it on and shows up in ``issues``; the informational
``deprecated_sensor_*`` notices never do.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager.binary_sensor import (
    PROBLEM_ISSUE_PREFIXES,
)
from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    DOMAIN,
    PLATFORMS,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.energy_balance import (
    COHERENCE_EXPIRED,
    COHERENCE_UNKNOWN,
)

PROBLEM = "binary_sensor.alpha_ems_problem"


def _healthy(entry: ConfigEntry) -> None:
    """Invented healthy state: the bare test setup has no LP outcome yet.

    Setup itself opens notices (an unconfirmed supplier profile, the LP-missing
    fallback); drop them so each test starts from no open repair.
    """
    registry = ir.async_get(entry.runtime_data.hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN:
            ir.async_delete_issue(entry.runtime_data.hass, domain, issue_id)
    live = entry.runtime_data.ems_live
    live.own_mode_active = False
    live.reason = None


def _read(hass: HomeAssistant, entry: ConfigEntry):
    entry.runtime_data.async_update_listeners()
    state = hass.states.get(PROBLEM)
    assert state is not None
    return state.state, state.attributes["issues"]


def _open_issue(hass: HomeAssistant, issue_id: str) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="ems_fallback",
    )


async def test_healthy_is_off_with_an_empty_list(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    _healthy(setup_integration)
    assert _read(hass, setup_integration) == ("off", [])


async def test_platform_is_registered() -> None:
    assert "binary_sensor" in PLATFORMS


@pytest.mark.parametrize(
    "issue_id", ["ems_fallback_invented", "battery_owner_invented", "weather_degraded"]
)
async def test_an_open_problem_repair_alone_gives_repair_open(
    hass: HomeAssistant, setup_integration: ConfigEntry, issue_id: str
) -> None:
    _healthy(setup_integration)
    _open_issue(hass, issue_id)
    assert _read(hass, setup_integration) == ("on", ["repair_open"])


async def test_a_deprecation_notice_leaves_the_sensor_off(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    _healthy(setup_integration)
    _open_issue(hass, "deprecated_sensor_x")
    assert _read(hass, setup_integration) == ("off", [])


async def test_only_the_problem_families_are_allow_listed() -> None:
    assert PROBLEM_ISSUE_PREFIXES == (
        "ems_fallback_",
        "battery_owner_",
        "weather_degraded",
    )


async def _use_steering(hass: HomeAssistant, entry: ConfigEntry, steering: str):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_STEERING: steering}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    _healthy(entry)


async def test_fallback_alone_gives_fallback_active(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    await _use_steering(hass, setup_integration, STEERING_EMS_LP)
    setup_integration.runtime_data.ems_live.own_mode_active = True
    assert _read(hass, setup_integration) == ("on", ["fallback_active"])


async def test_own_mode_outside_lp_steering_is_not_a_problem(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    await _use_steering(hass, setup_integration, STEERING_ALPHAESS_OWN)
    setup_integration.runtime_data.ems_live.own_mode_active = True
    # A repair raised by the reload itself may still count; the fallback does not.
    assert "fallback_active" not in _read(hass, setup_integration)[1]


@pytest.mark.parametrize("reason", ["stale_prices", "stale_pv_forecast"])
async def test_a_stale_input_reason_alone_gives_stale_data(
    hass: HomeAssistant, setup_integration: ConfigEntry, reason: str
) -> None:
    _healthy(setup_integration)
    setup_integration.runtime_data.ems_live.reason = reason
    assert _read(hass, setup_integration) == ("on", ["stale_data"])


async def test_unusable_control_coherence_alone_gives_stale_data(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    _healthy(setup_integration)
    coordinator = setup_integration.runtime_data
    coordinator._coherence = replace(COHERENCE_UNKNOWN, state=COHERENCE_EXPIRED)
    assert _read(hass, setup_integration) == ("on", ["stale_data"])


async def test_all_conditions_list_every_code(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    await _use_steering(hass, setup_integration, STEERING_EMS_LP)
    coordinator = setup_integration.runtime_data
    _open_issue(hass, "weather_degraded")
    coordinator.ems_live.own_mode_active = True
    coordinator.ems_live.reason = "stale_prices"
    assert _read(hass, setup_integration) == (
        "on",
        ["repair_open", "fallback_active", "stale_data"],
    )


async def test_the_sensor_survives_two_reloads(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    for _ in range(2):
        await hass.config_entries.async_reload(setup_integration.entry_id)
        await hass.async_block_till_done()
        _healthy(setup_integration)
        assert _read(hass, setup_integration) == ("off", [])


async def test_grid_outage_entities_exist_only_when_detection_is_configured(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    assert hass.states.get("binary_sensor.alpha_ems_grid_outage") is None
    assert hass.states.get("sensor.alpha_ems_outage_state") is None
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "outage_detect_inverter_work_mode": "sensor.test_invented_mode",
        },
    )
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.alpha_ems_grid_outage") is not None
    assert hass.states.get("sensor.alpha_ems_outage_state") is not None
