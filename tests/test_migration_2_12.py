"""Config entry 2.11 -> 2.12: ev_control_stage is stored, nothing is dropped."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _MINOR_STEPS, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_ELEVATED,
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_STORM,
    CONF_EMERGENCY_TARGET_WINTER,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_CONTROL_STAGE,
    CONF_PERMIT_BATTERY,
    CONF_PERMIT_BOILER,
    CONF_PERMIT_EV,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_EV_CONTROL_STAGE,
    DOMAIN,
    EV_CONTROL_STAGE_LIVE,
    EV_CONTROL_STAGE_SHADOW,
)

OUTAGE = {
    "outage_detect_phase_voltages": ["sensor.l1", "sensor.l2"],
    "outage_duration_p50_hours": 2.5,
    "outage_duration_p90_hours": 6.0,
    "outage_min_dwell_minutes": 7,
    "outage_phase_limit_kw": 4.2,
    "outage_protected_extra": ["switch.fridge"],
    "outage_voltage_threshold_v": 190.0,
}
OPTS = {
    **OUTAGE,
    CONF_EMERGENCY_RESERVE_ENABLED: True,
    CONF_EMERGENCY_TARGET_NORMAL: 12,
    CONF_EMERGENCY_TARGET_WINTER: 30,
    CONF_EMERGENCY_TARGET_ELEVATED: 45,
    CONF_EMERGENCY_TARGET_STORM: 60,
    "emergency_target_outage": 80,
    CONF_BATTERY_MIN_SOC_PERCENT: 10,
    "boiler_legionella_enabled": True,
    "boiler_legionella_min_c": 60.0,
    CONF_BOILER_CONTROL_ENABLED: True,
    CONF_EV_CONTROL_ENABLED: True,
    CONF_AIRCO_CONTROL_ENABLED: False,
    CONF_PERMIT_BATTERY: True,
    CONF_PERMIT_BOILER: False,
    CONF_PERMIT_EV: True,
    "other": {"a": 1},
}


def _entry(hass, options, minor=11):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


INVERTER_OPTIONS = {
    "inverter_ac_max_kw": 10.0,
    "inverter_model": "SMILE-G3-T10",
    "boiler_comfort_c": 52.5,  # minor 18: derived from the default band
}


def test_step_is_registered_and_version_is_13() -> None:
    assert CONFIG_ENTRY_MINOR_VERSION == 18
    assert (2, 11) in _MINOR_STEPS
    assert (2, 12) in _MINOR_STEPS


async def test_absent_stage_is_stored_as_shadow_and_nothing_else_changes(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass, OPTS)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, 18)
    assert entry.options[CONF_EV_CONTROL_STAGE] == EV_CONTROL_STAGE_SHADOW
    assert DEFAULT_EV_CONTROL_STAGE == EV_CONTROL_STAGE_SHADOW
    assert dict(entry.options) == {
        **OPTS,
        CONF_EV_CONTROL_STAGE: DEFAULT_EV_CONTROL_STAGE,
        **INVERTER_OPTIONS,
    }
    for key, value in OUTAGE.items():
        assert entry.options[key] == value


@pytest.mark.parametrize(
    "stored", [EV_CONTROL_STAGE_LIVE, EV_CONTROL_STAGE_SHADOW, "x"]
)
async def test_existing_stage_is_kept(hass: HomeAssistant, stored) -> None:
    entry = _entry(hass, {**OPTS, CONF_EV_CONTROL_STAGE: stored})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 18
    assert dict(entry.options) == {
        **OPTS,
        CONF_EV_CONTROL_STAGE: stored,
        **INVERTER_OPTIONS,
    }


async def test_control_and_permit_flags_never_become_live(hass: HomeAssistant) -> None:
    entry = _entry(hass, OPTS)
    await async_migrate_entry(hass, entry)
    for key in (
        CONF_BOILER_CONTROL_ENABLED,
        CONF_EV_CONTROL_ENABLED,
        CONF_AIRCO_CONTROL_ENABLED,
        CONF_PERMIT_BATTERY,
        CONF_PERMIT_BOILER,
        CONF_PERMIT_EV,
    ):
        assert entry.options[key] is OPTS[key]


async def test_current_entry_is_left_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, OPTS, minor=13)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 18
    assert dict(entry.options) == {**OPTS, **INVERTER_OPTIONS}


async def test_2_13_drops_the_own_price_switch_from_options_and_data(
    hass: HomeAssistant,
) -> None:
    """AC-3: the 2.14 step removes ``own_price_source_enabled`` and is idempotent."""
    key = "own_price_source_enabled"
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=13,
        data={"house_load_entity": "sensor.x", key: False},
        options={key: False, "keep": 1},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert key not in entry.options and key not in entry.data
    assert entry.options["keep"] == 1
    assert entry.data["house_load_entity"] == "sensor.x"
    snapshot = (dict(entry.data), dict(entry.options))
    assert await async_migrate_entry(hass, entry) is True
    assert (dict(entry.data), dict(entry.options)) == snapshot
    # Running the step itself again on an already clean entry changes nothing.
    _MINOR_STEPS[(2, 13)](hass, entry)
    assert (dict(entry.data), dict(entry.options)) == snapshot
