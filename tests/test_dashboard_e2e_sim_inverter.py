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
