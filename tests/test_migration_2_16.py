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
    assert CONFIG_ENTRY_MINOR_VERSION >= 16
    assert (2, 15) in _MINOR_STEPS


async def test_charge_limit_is_dropped_and_target_kept(hass: HomeAssistant) -> None:
    """AC-1."""
    entry = _entry(hass, {"ev_charge_limit": 0.8, "ev_target_soc": 0.8, "x": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert "ev_charge_limit" not in entry.options
    assert entry.options["ev_target_soc"] == 0.8
    assert entry.options["x"] == 1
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
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert {k: v for k, v in entry.options.items() if k in options} == options


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    """AC-4: a downgrade keeps the entry exactly as it is."""
    options = {"ev_charge_limit": 0.8}
    entry = _entry(hass, options, minor=18)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 18
    assert dict(entry.options) == options


WRONG = "sensor.alphaess_today_s_energy_charge_battery"
EASEE = "sensor.easee_sessie_energie"


def _register(hass, entity_id: str, platform: str, with_state: bool = True) -> None:
    from homeassistant.helpers import entity_registry as er

    domain, object_id = entity_id.split(".")
    er.async_get(hass).async_get_or_create(
        domain, platform, entity_id, suggested_object_id=object_id
    )
    if with_state:
        hass.states.async_set(
            entity_id,
            "1",
            {"device_class": "energy", "unit_of_measurement": "kWh"},
        )


async def test_battery_counter_is_remapped_to_easee_session_energy(
    hass: HomeAssistant,
) -> None:
    """AC-1 (and AC-5 for the new options key)."""
    _register(hass, WRONG, "alphaess")
    _register(hass, EASEE, "easee")
    entry = _entry(hass, {"ev_energy_added_entity": WRONG, "x": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["ev_energy_added_entity"] == EASEE
    assert entry.options["ev_energy_correction"] == {
        "entity": WRONG,
        "action": "remapped",
        "replacement": EASEE,
        "reason": "known_entity",
    }
    assert entry.options["x"] == 1


async def test_battery_counter_is_cleared_without_a_charger_sensor(
    hass: HomeAssistant,
) -> None:
    """AC-2: no Easee sensor (a non-Easee session sensor does not count)."""
    _register(hass, WRONG, "alphaess")
    _register(hass, "sensor.other_session_energy", "other")
    entry = _entry(hass, {"ev_energy_added_entity": WRONG})
    await async_migrate_entry(hass, entry)
    assert "ev_energy_added_entity" not in entry.options
    assert entry.options["ev_energy_correction"] == {
        "entity": WRONG,
        "action": "cleared",
        "replacement": None,
        "reason": "known_entity",
    }


async def test_platform_signal_catches_an_unlisted_inverter_counter(
    hass: HomeAssistant,
) -> None:
    _register(hass, "sensor.inverter_energy_charge", "alphaess")
    entry = _entry(hass, {"ev_energy_added_entity": "sensor.inverter_energy_charge"})
    await async_migrate_entry(hass, entry)
    assert "ev_energy_added_entity" not in entry.options
    assert entry.options["ev_energy_correction"]["reason"] == "battery_platform"


@pytest.mark.parametrize("good", [EASEE, "sensor.audi_energy_added"])
async def test_genuine_charger_or_car_entity_is_unchanged(
    hass: HomeAssistant, good: str
) -> None:
    """AC-3."""
    _register(hass, good, "easee")
    _register(hass, EASEE, "easee")
    entry = _entry(hass, {"ev_energy_added_entity": good})
    await async_migrate_entry(hass, entry)
    assert entry.options["ev_energy_added_entity"] == good
    assert "ev_energy_correction" not in entry.options
