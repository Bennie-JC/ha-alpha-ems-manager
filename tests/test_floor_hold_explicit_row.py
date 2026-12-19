"""An explicit LP ``hold`` row never writes or renews a dispatch (D-0387, #3076).

Synthetic values only; the fake-inverter harness of the other floor tests.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
    HoldExecutionRecord,
)
from custom_components.alpha_ems_manager.ems_plan_view import iso_utc
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)
from .test_floor_hold_gap import _arm_own_charge

_HIGH_SOC = 80.0


def _row(hass, reserve=None, *, action="hold", soc=_HIGH_SOC, start=NOW):
    coord = _coordinator(hass, reserve or _reserve(10, 30))
    coord.ems_live = SimpleNamespace(
        own_mode_active=False,
        source=SOURCE_LP,
        commanded_battery_kw=0.0,
        current_row_action=action,
        current_row_start=start,
    )
    coord._explicit_hold_row_now = False
    coord._hold_execution_record = None
    coord._read_soc_percent = lambda: soc
    return coord


async def _tick(coord, hass, now=NOW, snap=None):
    snap = snap or _snapshot(hass)
    coord._refresh_explicit_hold_row(now, snap)
    result = await coord._async_enforce_floor_hold(now, snap)
    await coord._async_renew_floor_hold(now, snap)
    return result


def _arm_own_hold(coord):
    """A floor hold of ours in memory, as an own-mode enforcement wrote it."""
    coord.ems_live.own_mode_active = True
    coord.ems_live.current_row_action = "charge"
    coord._explicit_hold_row_now = False
    coord._read_soc_percent = lambda: None


async def _own_mode_hold(hass, reserve):
    fake = _fake(hass)
    coord = _row(hass, reserve)
    _arm_own_hold(coord)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_hold is not None
    return fake, coord


async def _precondition_off(coord, hass, fake, name):
    snap = None
    if name == "control_off":
        coord.control_mode = const.CONTROL_MODE_OFF
    elif name == "no_readback":
        coord._floor_hold_percent = lambda: None
    elif name == "cutoff_pending":
        fake.inverter_cutoff = None
        fake.publish_inverter_cutoff()
    elif name == "foreign":
        coord._ownership_now = lambda s, n: const.OWNERSHIP_FOREIGN
        snap = SimpleNamespace(dispatch_active=True, dispatch_duration_minutes=30.0)
    elif name == "run":
        await _arm_own_charge(hass)
        coord.store = SimpleNamespace(execution_record={"x": 1})
        coord._carried = SimpleNamespace(run_id="r", actionable_at=lambda now: True)
    return snap


async def _precondition_off_names(hass, name):
    fake = _fake(hass)
    coord = _row(hass)
    snap = await _precondition_off(coord, hass, fake, name)
    return fake, coord, snap


async def test_a_stale_row_is_not_an_explicit_hold(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._refresh_explicit_hold_row(NOW + timedelta(minutes=16), _snapshot(hass))
    assert coord.hold_execution_record is None
    assert coord._explicit_hold_row_now is False


_BOUNDARY = NOW + timedelta(minutes=15)


async def test_a_flag_that_was_off_gets_no_grace(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._hold_execution_record = HoldExecutionRecord(
        quarter_start=iso_utc(NOW),
        decision=DECISION_MODEL_SELF_CONSUME,
        reason=const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN,
    )
    coord._refresh_explicit_hold_row(_BOUNDARY + timedelta(seconds=7), _snapshot(hass))
    assert coord._explicit_hold_row_now is False
    assert coord.hold_execution_record is None
