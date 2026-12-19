"""Every dispatch cutoff write is ``max(wanted, known inverter cutoff)``.

Synthetic values only. With the cutoff entity present but unreadable and nothing
persisted (the restart window) nothing is written and ``no_readback`` is
recorded; without any cutoff entity the write is allowed unchanged.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)

from .test_floor_enforcement_own_mode import (
    _STATES,
    _coordinator,
)

COORDINATOR = (
    Path(__file__).parents[1]
    / "custom_components"
    / "alpha_ems_manager"
    / "coordinator.py"
)


def _bare(hass: HomeAssistant):
    return _coordinator(hass, _STATES[0].values[0])


@pytest.mark.parametrize("wanted", [4, 30])
@pytest.mark.parametrize("known", [12, 20])
def test_live_known_cutoff_is_the_lower_bound(hass, wanted, known) -> None:
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, str(known), {"unit_of_measurement": "%"}
    )
    coord = _bare(hass)
    assert coord._safe_dispatch_cutoff(wanted) == max(wanted, known)
    assert not coord._inverter_cutoff_pending()


@pytest.mark.parametrize("wanted", [4, 30])
def test_persisted_value_is_the_lower_bound_when_live_is_unreadable(
    hass, wanted
) -> None:
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "unavailable")
    coord = _bare(hass)
    coord.store.last_inverter_cutoff_percent = 12.2
    assert coord._safe_dispatch_cutoff(wanted) == max(wanted, 13)


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_pending_readback_refuses_the_write(hass, state) -> None:
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, state)
    coord = _bare(hass)
    assert coord._inverter_cutoff_pending()
    assert coord._safe_dispatch_cutoff(30) is None


def test_no_entity_or_wrong_unit_keeps_the_old_behaviour(hass) -> None:
    coord = _bare(hass)
    assert coord._safe_dispatch_cutoff(5) == 5
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, "12", {"unit_of_measurement": "kWh"}
    )
    assert not coord._inverter_cutoff_pending()
    assert coord._safe_dispatch_cutoff(5) == 5


def test_every_dispatch_cutoff_plan_site_uses_a_safe_value() -> None:
    """Invariant: no planner call in the coordinator takes a raw cutoff."""
    tree = ast.parse(COORDINATOR.read_text())
    safe_names = {"safe_cutoff", "wanted", "floor"}
    sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None)
        if name == "plan_dispatch_cutoff":
            sites.append(node.args[0])
        elif name == "plan_dispatch_arm":
            sites.extend(
                k.value for k in node.keywords if k.arg == "cutoff_soc_percent"
            )
    assert sites
    for arg in sites:
        assert isinstance(arg, ast.Name) and arg.id in safe_names, ast.dump(arg)
    source = COORDINATOR.read_text()
    assert "command.cutoff_soc_percent)\n            stage_two" not in source
