"""The outage fallback source resolves phase voltages despite protection limits."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_recognition import (
    discover_phase_voltages,
    summarize_phase_voltage_discovery,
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


# --- "states" scope: the SoC entity has no entity-registry entry --------------


def _states_setup(hass, extra=()):
    """Synthetic YAML-style sensors: states only, no registry entries."""
    soc = "sensor.test_battery_soc"
    hass.states.async_set(soc, "55", {"device_class": "battery"})
    grid = {}
    for n in (1, 2, 3):
        entity = f"sensor.test_grid_voltage_l{n}"
        hass.states.async_set(entity, "231", {"device_class": "voltage"})
        grid[f"phase_{n}"] = entity
        hass.states.async_set(
            f"sensor.test_ovp_l{n}", "260", {"device_class": "voltage"}
        )
        hass.states.async_set(
            f"sensor.test_uvp_l{n}", "180", {"device_class": "voltage"}
        )
    for entity_id, value, attrs in extra:
        hass.states.async_set(entity_id, value, attrs)
    return soc, grid


async def test_states_scope_finds_exactly_one_voltage_per_phase(hass) -> None:
    soc, grid = _states_setup(hass)
    assert discover_phase_voltages(hass, soc) == grid
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 1, "2": 1, "3": 1}
    assert summary["dropped"] == {"1": None, "2": None, "3": None}


async def test_states_scope_excludes_protection_limits(hass) -> None:
    soc, grid = _states_setup(hass)
    found = discover_phase_voltages(hass, soc)
    assert not any("ovp" in v or "uvp" in v for v in found.values())
    # Limits alone never make a phase resolve.
    for n in (1, 2, 3):
        hass.states.async_remove(grid[f"phase_{n}"])
    assert discover_phase_voltages(hass, soc) == {}
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["dropped"] == dict.fromkeys("123", "protection_limit")


async def test_states_scope_needs_voltage_class_and_same_prefix(hass) -> None:
    soc, grid = _states_setup(
        hass,
        extra=[
            ("sensor.test_grid_power_l1", "5", {"device_class": "power"}),
            ("sensor.example_grid_voltage_l1", "230", {"device_class": "voltage"}),
        ],
    )
    assert discover_phase_voltages(hass, soc) == grid


async def test_states_scope_counts_unavailable_and_ties_break_on_grid(hass) -> None:
    soc, grid = _states_setup(
        hass,
        extra=[("sensor.test_voltage_l1", "unavailable", {"device_class": "voltage"})],
    )
    hass.states.async_set(grid["phase_2"], "unavailable", {"device_class": "voltage"})
    assert discover_phase_voltages(hass, soc) == grid
    hass.states.async_set(
        "sensor.test_x_voltage_l2", "unknown", {"device_class": "voltage"}
    )
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["candidates"]["2"] == 1
    # Two claimants, neither named grid: ambiguous.
    hass.states.async_remove(grid["phase_3"])
    hass.states.async_set("sensor.test_a_voltage_l3", "1", {"device_class": "voltage"})
    hass.states.async_set("sensor.test_b_voltage_l3", "1", {"device_class": "voltage"})
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["dropped"]["3"] == "ambiguous"
    assert "phase_3" not in discover_phase_voltages(hass, soc)


async def test_states_scope_skips_other_platform_registry_entries(hass) -> None:
    entry = er.async_get(hass).async_get_or_create(
        "sensor",
        "other_platform",
        "uid-x",
        suggested_object_id="test_grid_voltage_l1",
        original_device_class="voltage",
    )
    assert entry.entity_id == "sensor.test_grid_voltage_l1"
    soc, grid = _states_setup(hass)
    found = discover_phase_voltages(hass, soc)
    assert "phase_1" not in found
    assert found["phase_2"] == grid["phase_2"]


def _yaml_platform_setup(hass, *, phase_platform="yaml_p", unregistered=()):
    """SoC and grid voltages registered with a unique id, no device, no entry."""
    registry = er.async_get(hass)
    soc = registry.async_get_or_create(
        "sensor",
        "yaml_p",
        "uid-soc",
        suggested_object_id="test_battery_soc",
        original_device_class="battery",
    ).entity_id
    hass.states.async_set(soc, "55", {"device_class": "battery"})
    grid = {}
    names = {f"test_grid_voltage_l{n}": n for n in (1, 2, 3)}
    names |= {f"test_ovp_l{n}": None for n in (1, 2, 3)}
    for name, n in names.items():
        entity = f"sensor.{name}"
        if name not in unregistered:
            registry.async_get_or_create(
                "sensor",
                phase_platform,
                f"uid-{name}",
                suggested_object_id=name,
                original_device_class="voltage",
            )
        hass.states.async_set(entity, "231", {"device_class": "voltage"})
        if n is not None:
            grid[f"phase_{n}"] = entity
    return soc, grid


async def test_registered_yaml_anchor_without_device_uses_states_scope(hass) -> None:
    soc, grid = _yaml_platform_setup(hass)
    assert er.async_get(hass).async_get(soc).device_id is None
    assert discover_phase_voltages(hass, soc) == grid
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 1, "2": 1, "3": 1}


async def test_registered_yaml_anchor_skips_other_platform_voltages(hass) -> None:
    soc, _grid = _yaml_platform_setup(hass, phase_platform="other_platform")
    assert discover_phase_voltages(hass, soc) == {}
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["scope"] == "states"
    assert summary["candidates"] == {"1": 0, "2": 0, "3": 0}


async def test_registered_yaml_anchor_mixes_registered_and_unregistered(hass) -> None:
    soc, grid = _yaml_platform_setup(hass, unregistered=("test_grid_voltage_l2",))
    assert er.async_get(hass).async_get(grid["phase_2"]) is None
    assert discover_phase_voltages(hass, soc) == grid


async def test_registry_anchor_keeps_registry_scope(hass) -> None:
    soc, _grid = _register(hass)
    assert summarize_phase_voltage_discovery(hass, soc)["scope"] != "states"


async def test_stored_form_mapping_round_trips_to_phase_voltage_source(hass) -> None:
    """A mapping stored by the options form is used ahead of discovery."""
    from custom_components.alpha_ems_manager.config_flow import (
        _OUTAGE_PHASE_FIELDS,
    )

    assert _OUTAGE_PHASE_FIELDS == (
        "outage_phase_voltage_1",
        "outage_phase_voltage_2",
        "outage_phase_voltage_3",
    )
    stored = {f"phase_{n}": f"sensor.test_manual_l{n}" for n in (1, 2, 3)}
    options = {"outage_detect_phase_voltages": stored}
    _, discovered = _register(hass)
    assert effective_phases(options, discovered) == stored
    for entity_id in stored.values():
        hass.states.async_set(entity_id, "230.0")
    outage = OutagePublisher(options, discovered).update(hass.states, datetime.now(UTC))
    view = grid_outage_view(outage)
    assert view.source == "phase_voltage"
    assert view.is_on is False
