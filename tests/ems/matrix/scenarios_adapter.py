"""The single import point between the matrix and an installation builder.

This is a self-contained stub: ``build_installation`` registers a few minimal
synthetic entities derived from the flags. A follow-up swaps the body for the
scenario library and the real wizard flow; nothing else in the package builds
installations (a test enforces that). Synthetic data only, no network.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EMERGENCY_BACKUP_MAX_KW,
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_HAS_BACKUP,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_HAS_PV,
    CONF_PV_POWER_ENTITY,
    DOMAIN,
)

from .cases import PATH_UPGRADE, Case

CHARGER_ENTITY = "sensor.synthetic_charger"
_PV_POWER = "sensor.synthetic_pv_power"
_BATTERY_SOC = "sensor.synthetic_battery_soc"
_BATTERY_POWER = "sensor.synthetic_battery_power"


def build_installation(
    hass: HomeAssistant, case: Case, base_data: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Register the synthetic entities of ``case``; return (data, options).

    ``base_data`` is the always-present config payload. A fresh install carries
    the flag settings as options; an upgraded one has them in its data (the
    shape older releases stored) and starts with empty options.
    """
    settings: dict[str, Any] = {}
    states = hass.states
    if case.has("battery"):
        states.async_set(_BATTERY_SOC, 55, {"unit_of_measurement": "%"})
        states.async_set(_BATTERY_POWER, -664, {"unit_of_measurement": "W"})
        settings[CONF_BATTERY_SOC_ENTITY] = _BATTERY_SOC
        settings[CONF_BATTERY_POWER_ENTITY] = _BATTERY_POWER
    settings[CONF_HAS_PV] = case.has("pv")
    if case.has("pv"):
        states.async_set(_PV_POWER, 3000, {"unit_of_measurement": "W"})
        settings[CONF_PV_POWER_ENTITY] = _PV_POWER
    if case.has("ev"):
        states.async_set(CHARGER_ENTITY, 0, {"unit_of_measurement": "W"})
        settings[CONF_EV_CHARGER_ENTITY] = CHARGER_ENTITY
    if case.has("boiler"):
        settings[CONF_BOILER_PLANNING_ENABLED] = True
    if case.has("heat_pump"):
        settings[CONF_AIRCO_PLANNING_ENABLED] = True
    if case.has("ups"):
        settings[CONF_EMERGENCY_RESERVE_ENABLED] = True
        settings[CONF_EMERGENCY_HAS_BACKUP] = True
        settings[CONF_EMERGENCY_BACKUP_MAX_KW] = 5.0
        settings[CONF_EMERGENCY_CRITICAL_LOAD_KW] = 1.0
    # Keys of an absent device must not leak in from the base payload.
    data = {k: v for k, v in base_data.items() if k not in _flag_keys(case)}
    if case.path == PATH_UPGRADE:
        return {**data, **settings}, {}
    return data, settings


def _flag_keys(case: Case) -> set[str]:
    keys = set()
    if not case.has("battery"):
        keys |= {CONF_BATTERY_SOC_ENTITY, CONF_BATTERY_POWER_ENTITY}
    if not case.has("pv"):
        keys.add(CONF_PV_POWER_ENTITY)
    return keys


async def setup_installation(
    hass: HomeAssistant, case: Case, base: MockConfigEntry
) -> MockConfigEntry:
    """Build ``case`` and set up its config entry (no network)."""
    data, options = build_installation(hass, case, dict(base.data))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=base.title,
        data=data,
        options=options,
        version=base.version,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
