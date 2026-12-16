"""Every dispatch cutoff write is ``max(wanted, known inverter cutoff)``.

Synthetic values only. With the cutoff entity present but unreadable and nothing
persisted (the restart window) nothing is written and ``no_readback`` is
recorded; without any cutoff entity the write is allowed unchanged.
"""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)

from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)
from .test_floor_hold_cutoff import _cutoff_values, _recording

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


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_pending_readback_writes_no_hold_and_records_it(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 12.0
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, reserve)
    # The floor is known, then the read-back disappears (restart window).
    fake.inverter_cutoff = None
    fake.publish_inverter_cutoff()
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result != const.FLOOR_ENFORCE_WRITTEN
    assert coord.sends == 0
    assert coord._floor_hold is None


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize("known", [12.0, 40.0])
async def test_restored_hold_renewal_is_raised_to_the_known_cutoff(
    hass: HomeAssistant, reserve, floor, known
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = known
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, reserve)
    coord._floor_hold = (5, NOW - timedelta(hours=1))
    sent = _recording(coord, apply=False)
    await coord._async_renew_floor_hold(NOW, _snapshot(hass))
    cutoffs = [v for steps in sent for v in _cutoff_values(steps)]
    assert cutoffs
    assert all(v >= known for v in cutoffs)
    assert coord._floor_hold[0] >= known


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_restored_hold_renewal_is_skipped_while_pending(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = None
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, reserve)
    held = (5, NOW - timedelta(hours=1))
    coord._floor_hold = held
    sent = _recording(coord, apply=False)
    await coord._async_renew_floor_hold(NOW, _snapshot(hass))
    assert sent == []
    assert coord._floor_hold == held
    assert coord._control_events[0]["state"] == "no_readback"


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
