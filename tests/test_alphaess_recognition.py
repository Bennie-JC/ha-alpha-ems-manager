"""Tests for the read-only AlphaESS setup recogniser."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import alphaess_recognition as rec
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENTITIES,
    DISPATCH_MODE_SELECT,
    RECOGNITION_VERSION_SENSORS,
)

OPTIONS = tuple(f"Mode name ({n})" for n in (1, 2, 3, 4, 5, 6, 7, 19))


def _good() -> rec.RecognitionInputs:
    return rec.RecognitionInputs(
        model=None,
        firmware=None,
        version_sensors={e: "1.2.3" for e, _ in RECOGNITION_VERSION_SENSORS},
        select_options=OPTIONS,
        helpers_present=dict.fromkeys(DISPATCH_ENTITIES, True),
    )


def _failed(report: rec.RecognitionReport) -> list[str]:
    return [c.name for c in report.checks if not c.ok]


def test_module_imports_neither_adapter_nor_coordinator() -> None:
    tree = ast.parse(Path(rec.__file__).read_text())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(f"{node.module or ''} " + " ".join(a.name for a in node.names))
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    assert not [n for n in names if "alphaess_adapter" in n or "coordinator" in n]


def test_matching_input_is_recognised_and_null_identity_is_fine() -> None:
    report = rec.recognise(_good())
    assert report.recognised is True
    assert _failed(report) == []
    assert any(c.name == "registry_identity" for c in report.checks)


def test_missing_helper_fails_one_check() -> None:
    inputs = _good()
    present = dict(inputs.helpers_present)
    present[DISPATCH_ENTITIES[0]] = False
    report = rec.recognise(replace(inputs, helpers_present=present))
    assert _failed(report) == ["helpers_present"]
    assert report.recognised is False


def _opts(numbers) -> tuple[str, ...]:
    return tuple(f"Mode name ({n})" for n in numbers)


@pytest.mark.parametrize(
    "numbers",
    [
        [1, 2, 3, 4, 5, 6, 7, 19],
        [1, 2, 3, 4, 5, 6, 7, 8, 19],
        [1, 2, 3, 4, 5, 6, 7, 8],
        [1, 2, 6, 7],
    ],
)
def test_documented_mode_sets_pass(numbers) -> None:
    report = rec.recognise(replace(_good(), select_options=_opts(numbers)))
    assert _failed(report) == []
    assert report.recognised is True


@pytest.mark.parametrize(
    "options",
    [
        None,
        _opts([1, 2, 3, 4, 5, 6, 7, 19, 9]),
        _opts([1, 2, 3, 4, 5, 6, 7, 7]),
        (*_opts([1, 2, 6, 7]), "Unnumbered"),
        ("a",) * 8,
        _opts([2, 3, 4, 5, 6, 7, 19]),
        _opts([1, 3, 4, 5, 6, 7, 19]),
        _opts([1, 2, 3, 4, 5, 7, 19]),
        _opts([1, 2, 3, 4, 5, 6, 19]),
    ],
)
def test_options_unreadable_or_wrong_fail(options) -> None:
    report = rec.recognise(replace(_good(), select_options=options))
    assert _failed(report) == ["select_options"], options
    assert report.recognised is False


def test_version_sensors_are_informational_and_never_fail() -> None:
    entity = RECOGNITION_VERSION_SENSORS[0][0]
    assert not any("." in c.name for c in rec.recognise(_good()).checks)
    for value in (None, "garbage"):
        sensors = {e: "1.2.3" for e, _ in RECOGNITION_VERSION_SENSORS}
        sensors[entity] = value
        report = rec.recognise(replace(_good(), version_sensors=sensors))
        assert _failed(report) == []
        assert report.recognised is True
        check = next(c for c in report.checks if c.name == "version_sensor_1")
        assert "informational" in check.detail
    none = rec.recognise(replace(_good(), version_sensors={}))
    assert none.recognised is True


def test_all_checks_reported_when_everything_fails() -> None:
    bad = rec.RecognitionInputs(None, None, {}, None, {})
    report = rec.recognise(bad)
    assert len(report.checks) == len(rec.recognise(_good()).checks)
    # Version sensors and registry identity are informational.
    assert _failed(report) == ["helpers_present", "select_options"]


async def test_read_inputs_uses_state_options_attribute(hass: HomeAssistant) -> None:
    hass.states.async_set(DISPATCH_MODE_SELECT, "x", {"options": list(OPTIONS)})
    snap = SimpleNamespace(inverter_model="M", inverter_firmware="F")
    inputs = rec.read_recognition_inputs(hass, snap)
    assert inputs.select_options == OPTIONS
    assert (inputs.model, inputs.firmware) == ("M", "F")
    assert inputs.helpers_present[DISPATCH_MODE_SELECT] is True

    hass.states.async_set(DISPATCH_MODE_SELECT, "x", {"options": "nope"})
    assert rec.read_recognition_inputs(hass, None).select_options is None
    hass.states.async_remove(DISPATCH_MODE_SELECT)
    assert rec.read_recognition_inputs(hass, None).select_options is None


@pytest.mark.parametrize(
    ("entity_id", "device_class", "expected"),
    [
        ("sensor.inv_phase_a_voltage", "voltage", "phase_1"),
        ("sensor.inv_grid_l2_voltage", "voltage", "phase_2"),
        ("sensor.inv_phase_3_voltage", "voltage", "phase_3"),
        ("sensor.inv_battery_voltage", "voltage", None),
        ("sensor.inv_pv1_phase_a_voltage", "voltage", None),
        ("sensor.inv_phase_a_power", "power", None),
        ("sensor.inv_phase_a_voltage", None, None),
        ("number.inv_phase_a_voltage", "voltage", None),
        ("sensor.inv_grid_voltage", "voltage", None),
        ("sensor.inv_ovp_l1", "voltage", None),
        ("sensor.inv_uvp_l2", "voltage", None),
        ("sensor.inv_ovp_l3", "voltage", None),
        ("sensor.inv_voltage_phase_b_grid", "voltage", "phase_2"),
        ("sensor.meter_voltage_l2", "voltage", "phase_2"),
        ("sensor.inv_grovpid_voltage_l2", "voltage", "phase_2"),
    ],
)
def test_phase_voltage_key_assigns_only_grid_phases(
    entity_id: str, device_class: str | None, expected: str | None
) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        phase_voltage_key,
    )

    assert phase_voltage_key(entity_id, device_class) == expected


def test_discover_phase_voltages_without_anchor_is_empty() -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
    )

    assert discover_phase_voltages(None, None) == {}  # type: ignore[arg-type]


async def test_discover_phase_voltages_on_the_battery_device(hass) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
    )

    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "inv")}
    )
    other = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "other")}
    )

    def add(domain, name, device_id, device_class=None):
        return registry.async_get_or_create(
            domain,
            "test",
            f"{name}-{device_id}",
            suggested_object_id=name,
            device_id=device_id,
            original_device_class=device_class,
        ).entity_id

    soc = add("sensor", "inv_battery_soc", device.id, "battery")
    add("sensor", "inv_battery_voltage", device.id, "voltage")
    add("sensor", "inv_pv1_voltage", device.id, "voltage")
    add("sensor", "inv_phase_a_current", device.id, "current")
    one = add("sensor", "inv_phase_a_voltage", device.id, "voltage")
    two = add("sensor", "inv_phase_b_voltage", device.id, "voltage")
    three = add("sensor", "inv_phase_c_voltage", device.id, "voltage")
    add("sensor", "other_phase_a_voltage", other.id, "voltage")

    assert discover_phase_voltages(hass, soc) == {
        "phase_1": one,
        "phase_2": two,
        "phase_3": three,
    }
    # Two entities claiming one phase are ambiguous and left out.
    # (neither carries the ``grid`` token, so the tie-break cannot decide).
    add("sensor", "inv_l1_voltage", device.id, "voltage")
    assert discover_phase_voltages(hass, soc) == {"phase_2": two, "phase_3": three}
    # Exactly one of the candidates named ``grid`` wins the tie-break.
    grid_one = add("sensor", "inv_grid_l1_voltage", device.id, "voltage")
    assert discover_phase_voltages(hass, soc)["phase_1"] == grid_one
    assert discover_phase_voltages(hass, "sensor.missing") == {}


async def test_discover_phase_voltages_ignores_limits_and_breaks_ties(hass) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
    )

    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "inv2")}
    )
    registry = er.async_get(hass)

    def add(name):
        return registry.async_get_or_create(
            "sensor",
            "test",
            name,
            suggested_object_id=name,
            device_id=device.id,
            original_device_class="voltage",
        ).entity_id

    soc = add("inv_battery_soc")
    grid = {n: add(f"inv_voltage_phase_{c}_grid") for n, c in enumerate("abc", 1)}
    for n in (1, 2, 3):
        add(f"inv_ovp_l{n}")
        add(f"inv_uvp_l{n}")
    add("inv_battery_voltage")
    add("inv_pv1_voltage")
    assert discover_phase_voltages(hass, soc) == {
        f"phase_{n}": e for n, e in grid.items()
    }
    # Tie-break: a second non-grid candidate for phase 1 still resolves to grid.
    add("inv_phase_a_extra")
    assert discover_phase_voltages(hass, soc)["phase_1"] == grid[1]
    # Two grid candidates (or none) drop the phase.
    add("inv_grid_phase_a_voltage")
    assert "phase_1" not in discover_phase_voltages(hass, soc)


def _registry_setup(hass, *, other_entry: bool = False):
    """SoC on device A; helper ``add`` places entities on A or B (same entry)."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    foreign = MockConfigEntry(domain="test")
    foreign.add_to_hass(hass)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    dev_a = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "a")}
    )
    dev_b = devices.async_get_or_create(
        config_entry_id=(foreign if other_entry else entry).entry_id,
        identifiers={("test", "b")},
    )

    def add(name, device, device_class="voltage", **kwargs):
        return registry.async_get_or_create(
            "sensor",
            "test",
            f"{name}-{device.id}",
            suggested_object_id=name,
            device_id=device.id,
            config_entry=foreign if (device is dev_b and other_entry) else entry,
            original_device_class=device_class,
            **kwargs,
        ).entity_id

    soc = add("inv_battery_soc", dev_a, "battery")
    return soc, dev_a, dev_b, add


async def test_discovery_searches_every_device_of_the_config_entry(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
        summarize_phase_voltage_discovery,
    )

    soc, _a, dev_b, add = _registry_setup(hass)
    ids = [add(f"inv_voltage_phase_{p}_grid", dev_b) for p in "abc"]
    add("inv_ovp_l1_voltage", dev_b)
    add("inv_uvp_voltage", dev_b)
    assert discover_phase_voltages(hass, soc) == {
        "phase_1": ids[0],
        "phase_2": ids[1],
        "phase_3": ids[2],
    }
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary == {
        "scope": "config_entry",
        "candidates": {"1": 1, "2": 1, "3": 1},
        "dropped": {"1": None, "2": None, "3": None},
    }
    assert "sensor." not in repr(summary)


async def test_discovery_ignores_other_config_entries(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
        summarize_phase_voltage_discovery,
    )

    soc, _a, dev_b, add = _registry_setup(hass, other_entry=True)
    for p in "abc":
        add(f"inv_voltage_phase_{p}_grid", dev_b)
    assert discover_phase_voltages(hass, soc) == {}
    assert summarize_phase_voltage_discovery(hass, soc) == {
        "scope": "config_entry",
        "candidates": {"1": 0, "2": 0, "3": 0},
        "dropped": {"1": "none", "2": "none", "3": "none"},
    }


async def test_discovery_device_first_wins(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
        summarize_phase_voltage_discovery,
    )

    soc, dev_a, dev_b, add = _registry_setup(hass)
    own = [add(f"inv_voltage_phase_{p}", dev_a) for p in "abc"]
    for p in "abc":
        add(f"inv_voltage_phase_{p}_grid", dev_b)
    assert list(discover_phase_voltages(hass, soc).values()) == own
    assert summarize_phase_voltage_discovery(hass, soc)["scope"] == "device"


async def test_discovery_summary_reports_ambiguous_and_protection_limit(hass) -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
        summarize_phase_voltage_discovery,
    )

    soc, dev_a, dev_b, add = _registry_setup(hass)
    add("inv_voltage_phase_a_one", dev_a)
    add("inv_voltage_phase_a_two", dev_b)
    add("inv_voltage_phase_b_grid", dev_b)
    add("inv_ovp_l3", dev_b)
    result = discover_phase_voltages(hass, soc)
    assert set(result) == {"phase_2"}
    summary = summarize_phase_voltage_discovery(hass, soc)
    assert summary["dropped"] == {"1": "ambiguous", "2": None, "3": "protection_limit"}
    assert summary["candidates"] == {"1": 2, "2": 1, "3": 0}


async def test_discovery_skips_disabled_entries(hass) -> None:
    from homeassistant.helpers.entity_registry import RegistryEntryDisabler

    from custom_components.alpha_ems_manager.alphaess_recognition import (
        discover_phase_voltages,
        summarize_phase_voltage_discovery,
    )

    soc, _a, dev_b, add = _registry_setup(hass)
    add("inv_voltage_phase_a_grid", dev_b)
    add(
        "inv_voltage_phase_a_spare",
        dev_b,
        disabled_by=RegistryEntryDisabler.USER,
    )
    assert "phase_1" in discover_phase_voltages(hass, soc)
    assert summarize_phase_voltage_discovery(hass, soc)["candidates"]["1"] == 1


def test_discovery_summary_without_anchor() -> None:
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        summarize_phase_voltage_discovery,
    )

    summary = summarize_phase_voltage_discovery(None, None)  # type: ignore[arg-type]
    assert summary["scope"] == "none"
    assert set(summary["dropped"].values()) == {"none"}
