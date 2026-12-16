"""The control tick feeds the planner's export gate (#2416). Synthetic data."""

from __future__ import annotations

from dataclasses import replace

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import CONTROL_MODE_OFF

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
    step_once,
)


async def test_closed_export_gate_reaches_the_next_problem(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,  # noqa: F811
) -> None:
    coordinator = await live_coordinator(hass, config_data)
    coordinator.config = replace(coordinator.config, allow_battery_export=True)
    await step_once(hass, coordinator, live_surface)
    assert coordinator.battery_export_plannable is True
    assert coordinator.battery_export_block_reason is None

    # Execution disabled is a persistent refusal: the tick must close the gate.
    coordinator.config = replace(coordinator.config, control_execution_enabled=False)
    await step_once(hass, coordinator, live_surface, minute=0)
    assert coordinator.battery_export_plannable is False
    assert coordinator.battery_export_block_reason == "execution_disabled"

    # Off is advisory again: the gate reopens.
    coordinator.set_control_mode(CONTROL_MODE_OFF)
    await step_once(hass, coordinator, live_surface, minute=15)
    assert coordinator.battery_export_plannable is True


async def test_option_off_closes_the_gate_and_is_reported(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,  # noqa: F811
) -> None:
    coordinator = await live_coordinator(hass, config_data)
    coordinator.config = replace(coordinator.config, allow_battery_export=False)
    report = await step_once(hass, coordinator, live_surface)
    assert coordinator.battery_export_plannable is False
    assert coordinator.battery_export_block_reason == "battery_export_not_allowed"
    assert report["battery_export_plan_gate"] == {
        "plannable": False,
        "closed_by": "battery_export_not_allowed",
    }

    coordinator.set_control_mode(CONTROL_MODE_OFF)
    report = await step_once(hass, coordinator, live_surface, minute=15)
    assert report["battery_export_plan_gate"]["closed_by"] == (
        "battery_export_not_allowed"
    )
    assert coordinator.battery_export_plannable is False
    assert coordinator.battery_export_block_reason == "battery_export_not_allowed"

    coordinator.config = replace(coordinator.config, allow_battery_export=True)
    await step_once(hass, coordinator, live_surface, minute=30)
    assert coordinator.battery_export_plannable is True
    assert coordinator.battery_export_block_reason is None
