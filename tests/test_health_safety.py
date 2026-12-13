"""Safety provisions are fed from options and coordinator state."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.health import run_checks
from custom_components.alpha_ems_manager.ems.health.checks_system import (
    SAFETY_KEY,
    SafetySnapshot,
)
from custom_components.alpha_ems_manager.ems_runtime import health_collect
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    build_registry,
    collect_inputs,
    safety_snapshot,
)


def _fake(**over):
    base = {
        "config": SimpleNamespace(control_execution_enabled=False),
        "outage_approval": {"simulation_approved": False},
        "emergency_reserve": None,  # feature off: still a provision
        "entry": None,
        "control_report": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _safety_results(coordinator):
    return [
        r
        for r in run_checks(collect_inputs(coordinator), build_registry())
        if r.check_id == "safety_provisions"
    ]


def test_all_provisions_give_ok_and_disabled_reserve_is_no_problem() -> None:
    assert safety_snapshot(_fake()) == SafetySnapshot(True, True, True, True)
    results = _safety_results(_fake())
    assert [(r.severity, r.fix_key) for r in results] == [("ok", "health.safety_ok")]


def test_an_empty_protected_set_gives_a_problem() -> None:
    with patch.object(health_collect, "CONFLICTING_FAMILIES", ()):
        results = _safety_results(_fake())
    assert [(r.severity, r.fix_key, r.params) for r in results] == [
        ("problem", "health.safety_missing", {"provision": "protected_entities"})
    ]


def test_each_removed_provision_is_named() -> None:
    cases = {
        "write_gates": _fake(config=SimpleNamespace()),
        "outage_detection": _fake(outage_approval=None),
        "reserve": SimpleNamespace(
            config=SimpleNamespace(control_execution_enabled=True),
            outage_approval={},
            entry=None,
            control_report=None,
        ),
    }
    for name, coordinator in cases.items():
        results = _safety_results(coordinator)
        assert [r.params for r in results] == [{"provision": name}], name


async def test_hass_level_coordinator_has_all_provisions(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    assert collect_inputs(coordinator).values[SAFETY_KEY] == SafetySnapshot(
        True, True, True, True
    )
