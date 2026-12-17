"""The outage fallback source resolves phase voltages despite protection limits."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_recognition import (
    discover_phase_voltages,
)
from custom_components.alpha_ems_manager.ems.outage.grid_outage_view import (
    grid_outage_view,
)
from custom_components.alpha_ems_manager.ems.outage.publisher import (
    OutagePublisher,
    effective_phases,
    outage_detection_configured,
)


def _register(hass, with_phase_voltages: bool = True):
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "bat")}
    )
    registry = er.async_get(hass)

    def add(name, device_class="voltage"):
        return registry.async_get_or_create(
            "sensor",
            "test",
            name,
            suggested_object_id=name,
            device_id=device.id,
            original_device_class=device_class,
        ).entity_id

    soc = add("bat_soc", "battery")
    add("bat_battery_voltage")
    add("bat_pv1_voltage")
    add("bat_pv2_voltage")
    grid = {}
    if with_phase_voltages:
        for n, c in enumerate("abc", 1):
            grid[f"phase_{n}"] = add(f"bat_voltage_phase_{c}_grid")
            add(f"test_bat_ovp_l{n}")
            add(f"test_bat_uvp_l{n}")
    return soc, grid


async def test_fallback_finds_three_grid_voltages_and_reports_source(hass) -> None:
    soc, grid = _register(hass)
    discovered = discover_phase_voltages(hass, soc)
    assert discovered == grid

    for entity_id in discovered.values():
        hass.states.async_set(entity_id, "231.0")
    for n in (1, 2, 3):
        hass.states.async_set(f"sensor.test_bat_ovp_l{n}", "260")
        hass.states.async_set(f"sensor.test_bat_uvp_l{n}", "180")

    options: dict = {}
    assert outage_detection_configured(options, discovered)
    publisher = OutagePublisher(options, discovered)
    outage = publisher.update(hass.states, datetime.now(UTC))
    view = grid_outage_view(outage)
    assert view.source == "phase_voltage"
    assert view.is_on is False
    assert view.detection_state == "good"
    assert view.reason is None


async def test_manual_phase_voltages_win(hass) -> None:
    _, grid = _register(hass)
    manual = {"phase_1": "sensor.test_manual_a"}
    options = {"outage_detect_phase_voltages": manual}
    assert effective_phases(options, grid) == manual


async def test_no_phase_voltage_entity_stays_empty(hass) -> None:
    soc, _ = _register(hass, with_phase_voltages=False)
    discovered = discover_phase_voltages(hass, soc)
    assert discovered == {}
    assert not outage_detection_configured({}, discovered)
    view = grid_outage_view(None)
    assert view.is_on is None
    assert view.reason == "no outage source found"
