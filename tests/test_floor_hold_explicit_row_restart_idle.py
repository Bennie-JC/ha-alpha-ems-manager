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
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
)

from .test_floor_enforcement_own_mode import _STATES, NOW, _fake
from .test_floor_hold_explicit_row import _precondition_off, _row, _tick


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_restart_writes_nothing(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    before = _row(hass, reserve)
    assert await _tick(before, hass) == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    # Restart in the middle of the hold row: all in-memory state is gone.
    fresh = _row(hass, reserve)
    assert fresh._floor_hold is None
    assert fresh.hold_execution_record is None
    result = await _tick(fresh, hass, NOW + timedelta(minutes=5))
    assert result == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert fake.total_writes == 0
    assert fake.inverter_mode() != "dispatch"
    assert fresh._floor_hold is None
    assert fresh.hold_execution_record.decision == DECISION_MODEL_SELF_CONSUME
    assert fresh.hold_execution_record.reason == (
        const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    )
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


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
    fresh = _row(hass, reserve)
    snap = await _precondition_off(fresh, hass, fake, name)
    assert await _tick(fresh, hass, NOW + timedelta(minutes=2), snap) == reason
    assert fake.total_writes == 0
    assert fresh.hold_execution_record.decision == DECISION_MODEL_SELF_CONSUME
    assert fresh.hold_execution_record.reason == (
        const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    )


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_idle_writes_no_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _row(hass, reserve)
    # Idle: no own mode, no run, no carried publication, no hold yet.
    assert coord.ems_live.own_mode_active is False
    assert coord._carried is None
    assert coord._floor_hold is None
    assert await _tick(coord, hass) == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert fake.total_writes == 0
    assert fake.inverter_mode() != "dispatch"
    assert coord.hold_execution_record.decision == DECISION_MODEL_SELF_CONSUME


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
