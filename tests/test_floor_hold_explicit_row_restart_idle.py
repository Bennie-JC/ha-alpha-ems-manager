"""Restart and idle cases for an explicit LP ``hold`` row above the floor (#2636).

Synthetic values only; the fake-inverter harness of the other floor tests. Every
case runs over the three reserve states (off, on-not-raised, on-raised).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
    DECISION_WRITE_HOLD,
)

from .test_floor_enforcement_own_mode import _STATES, NOW, _fake
from .test_floor_hold_explicit_row import _precondition_off, _row, _tick


def _assert_managed_hold(fake, floor):
    registers = fake.read_back()
    assert fake.inverter_mode() == "dispatch"
    assert registers[DISPATCH_POWER] == 0.0
    # AC-3: never below the read-back inverter cutoff (nor the write floor).
    assert registers[DISPATCH_CUTOFF_SOC] >= max(float(floor), fake.inverter_cutoff)
    assert registers[DISPATCH_CUTOFF_SOC] == max(float(floor), fake.inverter_cutoff)
    # The inverter's own persistent cutoff is never touched.
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_restart_reexecutes_the_power_zero_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    before = _row(hass, reserve)
    assert await _tick(before, hass) == const.FLOOR_ENFORCE_WRITTEN
    # Restart in the middle of the hold row: all in-memory state is gone.
    fresh = _row(hass, reserve)
    assert fresh._floor_hold is None
    assert fresh.hold_execution_record is None
    again = NOW + timedelta(minutes=5)
    result = await _tick(fresh, hass, again)
    assert result == const.FLOOR_ENFORCE_WRITTEN
    _assert_managed_hold(fake, floor)
    assert fresh.hold_execution_record.decision == DECISION_WRITE_HOLD
    assert fresh._floor_hold is not None


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_restart_cutoff_not_below_inverter_cutoff(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 45.0
    fake.publish_inverter_cutoff()
    await _tick(_row(hass, reserve), hass)
    fresh = _row(hass, reserve)
    assert await _tick(fresh, hass, NOW + timedelta(minutes=3)) == (
        const.FLOOR_ENFORCE_WRITTEN
    )
    _assert_managed_hold(fake, floor)
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 45.0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("no_readback", const.FLOOR_ENFORCE_NO_READBACK),
        ("cutoff_pending", const.FLOOR_ENFORCE_NO_READBACK),
        ("control_off", const.FLOOR_ENFORCE_NOT_LIVE),
    ],
)
async def test_explicit_hold_row_restart_without_a_precondition_names_the_reason(
    hass: HomeAssistant, reserve, floor, name, reason
) -> None:
    fake = _fake(hass)
    await _tick(_row(hass, reserve), hass)
    writes = fake.total_writes
    fresh = _row(hass, reserve)
    snap = await _precondition_off(fresh, hass, fake, name)
    assert await _tick(fresh, hass, NOW + timedelta(minutes=2), snap) == reason
    # Nothing written, a reason recorded; the running hold is left as it was.
    assert fake.total_writes == writes
    assert fresh.hold_execution_record.decision == DECISION_MODEL_SELF_CONSUME
    assert fresh.hold_execution_record.reason == reason
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_POWER] == 0.0
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_idle_writes_the_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _row(hass, reserve)
    # Idle: no own mode, no run, no carried publication, no hold yet.
    assert coord.ems_live.own_mode_active is False
    assert coord._carried is None
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_managed_hold(fake, floor)
    assert coord.hold_execution_record.decision == DECISION_WRITE_HOLD


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize("action", ["charge", "discharge", "self_consume", None])
async def test_explicit_hold_row_idle_non_hold_row_writes_no_stray_hold(
    hass: HomeAssistant, reserve, floor, action
) -> None:
    fake = _fake(hass)
    coord = _row(hass, reserve, action=action)
    assert coord._carried is None
    for minute in range(0, 10):
        result = await _tick(coord, hass, NOW + timedelta(minutes=minute))
        assert result == const.FLOOR_ENFORCE_ABOVE_FLOOR
    assert fake.total_writes == 0
    assert fake.inverter_mode() != "dispatch"
    assert coord._floor_hold is None
    assert coord.hold_execution_record is None
    assert coord._explicit_hold_row_now is False
