"""Unit tests of the simulated inverter stub; they never import Home Assistant."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from scripts.dashboard_e2e import seed

CORE_PATH = seed.SIM_INVERTER_STUB_SOURCE / "core.py"


def _load_core():
    # Loaded by path: the package __init__ imports Home Assistant.
    spec = importlib.util.spec_from_file_location("e2e_sim_inverter_core", CORE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses needs the module registered
    spec.loader.exec_module(module)
    return module


core = _load_core()
NUMBER = "number.sim_inverter_max_charge_power"
SELECT = "select.sim_inverter_work_mode"
SWITCH = "switch.sim_inverter_charger_enabled"


def test_write_is_recorded_and_read_back() -> None:
    store = core.SimStore()
    store.write(NUMBER, 2500.0)
    store.write(SELECT, "force_charge")
    store.write(SWITCH, True)
    store.write(NUMBER, 1200)
    assert store.writes == [
        (NUMBER, 2500.0),
        (SELECT, "force_charge"),
        (SWITCH, True),
        (NUMBER, 1200),
    ]
    assert store.read(NUMBER) == 1200
    assert store.read(SELECT) == "force_charge"
    assert store.read(SWITCH) is True


def test_read_before_any_write_returns_the_initial_value() -> None:
    store = core.SimStore()
    assert store.read(SELECT) == "self_use"
    assert store.read(SWITCH) is False
    assert store.writes == []


@pytest.mark.parametrize(
    "target",
    [
        "sensor.sim_inverter_max_charge_power",
        "sensor.test_house_power",
        "number.other_inverter_max_charge_power",
        "number.sim_inverter_unknown",
        "light.sim_inverter_max_charge_power",
        "",
        None,
    ],
)
def test_non_simulated_target_is_refused_and_not_recorded(target) -> None:
    store = core.SimStore()
    with pytest.raises(core.RefusedTarget):
        store.write(target, 1)
    with pytest.raises(core.RefusedTarget):
        store.read(target)
    assert store.writes == []


@pytest.mark.parametrize(
    ("target", "value"),
    [
        (NUMBER, -1),
        (NUMBER, 99999),
        (NUMBER, "100"),
        (NUMBER, True),
        (SELECT, "nonsense"),
        (SWITCH, 1),
    ],
)
def test_invalid_value_is_rejected_and_not_recorded(target, value) -> None:
    store = core.SimStore()
    before = store.read(target)
    with pytest.raises(ValueError, match=r"needs|range|option"):
        store.write(target, value)
    assert store.writes == []
    assert store.read(target) == before


def test_every_entity_is_in_the_simulated_domain() -> None:
    assert {e.platform for e in core.ENTITIES} == {"number", "select", "switch"}
    for entity in core.ENTITIES:
        assert entity.entity_id.split(".", 1)[1].startswith(core.OBJECT_PREFIX)


def test_pure_module_imports_no_home_assistant() -> None:
    source = CORE_PATH.read_text()
    assert "homeassistant" not in source


def test_seed_copies_the_stub(tmp_path: Path) -> None:
    seed.seed_config_dir(tmp_path, 8123)
    copied = tmp_path / "custom_components" / seed.SIM_INVERTER_DOMAIN
    for name in ("__init__.py", "core.py", "manifest.json", "number.py"):
        assert (copied / name).exists()


def test_writes_for_lists_the_accepted_writes_of_one_entity() -> None:
    store = core.SimStore()
    power = "number.sim_inverter_dispatch_power"
    store.write(power, -2.3)
    store.write(SWITCH, True)
    with pytest.raises(ValueError, match="range"):
        store.write(power, -21.0)
    assert store.writes_for(power) == [-2.3]
    with pytest.raises(core.RefusedTarget):
        store.writes_for("number.real_inverter_power")


def test_dispatch_entities_accept_the_package_values() -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_MODE_LABELS,
        GATED_DISPATCH_MODE_LABELS,
    )

    assert set(core.DISPATCH_MODE_OPTIONS) == {
        *DISPATCH_MODE_LABELS.values(),
        *GATED_DISPATCH_MODE_LABELS.values(),
    }
    store = core.SimStore()
    store.write("select.sim_inverter_dispatch_mode", DISPATCH_MODE_LABELS[2])
    store.write("number.sim_inverter_dispatch_power", -20.0)
    store.write("number.sim_inverter_dispatch_cutoff_soc", 95.0)
    store.write("number.sim_inverter_dispatch_duration", 20.0)


def test_fake_services_are_registered_for_the_simulated_domain() -> None:
    source = (seed.SIM_INVERTER_STUB_SOURCE / "__init__.py").read_text()
    for name in ("set_value", "select_option", "turn_on", "turn_off"):
        assert f'"{name}"' in source
    assert "ENTITY_IDS" in source  # every call is checked against the stub's ids


# --- read-back mirror and register sensors ----------------------------------


def test_every_dispatch_write_has_a_mirror_on_its_helper() -> None:
    from custom_components.alpha_ems_manager import alphaess_device as dev

    assert set(core.MIRRORS.values()) == set(dev.DISPATCH_ENTITIES)
    assert core.mirror_call("switch.sim_inverter_dispatch_enable", True) == (
        "input_boolean",
        "turn_on",
        {"entity_id": dev.DISPATCH_ENABLE},
    )
    assert core.mirror_call("switch.sim_inverter_dispatch_enable", False)[1] == (
        "turn_off"
    )
    assert core.mirror_call("number.sim_inverter_dispatch_power", -4.5) == (
        "input_number",
        "set_value",
        {"entity_id": dev.DISPATCH_POWER, "value": -4.5},
    )
    assert core.mirror_call(
        "select.sim_inverter_dispatch_mode", "Optimise Consumption (6)"
    )[1:] == (
        "select_option",
        {
            "entity_id": dev.DISPATCH_MODE_SELECT,
            "option": "Optimise Consumption (6)",
        },
    )
    assert core.mirror_call(NUMBER, 1.0) is None


def test_register_sensors_read_back_what_was_written() -> None:
    from custom_components.alpha_ems_manager import alphaess_device as dev

    store = core.SimStore()
    idle = core.readback_states(store)
    assert idle[dev.SENSOR_DISPATCH_START][0] == "0"
    store.write("select.sim_inverter_dispatch_mode", dev.DISPATCH_MODE_LABELS[2])
    store.write("number.sim_inverter_dispatch_power", -4.5)
    store.write("number.sim_inverter_dispatch_cutoff_soc", 80.0)
    store.write("number.sim_inverter_dispatch_duration", 20.0)
    store.write("switch.sim_inverter_dispatch_enable", True)
    states = core.readback_states(store)
    assert states[dev.SENSOR_DISPATCH_START][0] == "1"
    assert states[dev.SENSOR_DISPATCH_MODE][0] == "2"
    assert states[dev.SENSOR_DISPATCH_ACTIVE_POWER][0] == "-4500"
    assert states[dev.SENSOR_DISPATCH_SOC][0] == "80.0"
    assert states[dev.SENSOR_DISPATCH_TIME][0] == "1200"


def test_inverter_cutoff_is_published_but_never_written() -> None:
    from custom_components.alpha_ems_manager import alphaess_device as dev

    assert core.CUTOFF_SENSOR == dev.SENSOR_DISCHARGE_CUTOFF_SOC
    assert core.INVERTER_CUTOFF_PERCENT == 10
    assert all("cutoff" in e.key for e in core.ENTITIES if "cutoff" in e.key)
    states = core.readback_states(core.SimStore())
    assert states[core.CUTOFF_SENSOR][0] == "10"
    # Nothing in the sim can be written to the inverter's own cutoff register.
    assert core.CUTOFF_SENSOR not in core.ENTITY_IDS
    assert not any(t == core.CUTOFF_SENSOR for t in core.MIRRORS.values())
