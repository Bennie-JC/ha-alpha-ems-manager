"""Config entry 2.15 -> 2.16: the retired ``ev_charge_limit`` option is dropped."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _MINOR_STEPS, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)

from .ems.test_ev_inputs import NOW, SOC_OPTS


def _entry(hass, options, minor=15):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


def test_step_is_registered() -> None:
    assert CONFIG_ENTRY_MINOR_VERSION == 16
    assert (2, 15) in _MINOR_STEPS


async def test_charge_limit_is_dropped_and_target_kept(hass: HomeAssistant) -> None:
    """AC-1."""
    entry = _entry(hass, {"ev_charge_limit": 0.8, "ev_target_soc": 0.8, "x": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, 16)
    assert dict(entry.options) == {"ev_target_soc": 0.8, "x": 1}
    assert dict(entry.data) == {"n": 1}


async def test_planned_target_is_car_limit_after_migration(
    hass: HomeAssistant,
) -> None:
    """AC-2: a readable 100 % car limit plans to 100 % (50 kWh car, SoC 50 %)."""
    entry = _entry(hass, {**SOC_OPTS, "ev_charge_limit": 0.8, "ev_target_soc": 0.8})
    await async_migrate_entry(hass, entry)
    opts = {
        **entry.options,
        "ev_charge_limit_entity": "number.car_limit",
    }
    assert "ev_charge_limit" not in opts
    st = EvState(True, soc=50.0, soc_health="ok", car_limit=100.0)
    r = ev_spec_from_state(opts, st, NOW)
    assert r.target_source == "car_limit"
    assert r.spec.soft_target_kwh == pytest.approx(25.0)


async def test_entry_without_the_key_is_otherwise_unchanged(
    hass: HomeAssistant,
) -> None:
    """AC-3."""
    options = {"ev_target_soc": 0.7, "other": {"a": 1}}
    entry = _entry(hass, options)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 16
    assert dict(entry.options) == options


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    """AC-4: a downgrade keeps the entry exactly as it is."""
    options = {"ev_charge_limit": 0.8}
    entry = _entry(hass, options, minor=17)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 17
    assert dict(entry.options) == options
