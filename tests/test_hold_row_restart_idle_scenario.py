"""Scenario: a hold row across a restart and an idle stretch (#2636).

Synthetic values only. One story per reserve state: the row holds, the EMS
restarts mid-row, stays idle through the next hold row, then the row stops being
a hold and the stray hold goes away without any further write.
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

from .test_floor_enforcement_own_mode import _STATES, NOW, _fake
from .test_floor_hold_explicit_row import _row, _tick


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_hold_row_scenario_restart_then_idle(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 12.0
    fake.publish_inverter_cutoff()
    expected = max(float(floor), 12.0)

    def held() -> None:
        assert fake.inverter_mode() == "dispatch"
        assert fake.read_back()[DISPATCH_POWER] == 0.0
        assert fake.read_back()[DISPATCH_CUTOFF_SOC] == expected

    # Quarter 1: the hold row is executed.
    coord = _row(hass, reserve)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    held()
    # Restart mid-row: the hold is executed again, never left unmanaged.
    restarted = _row(hass, reserve)
    mid = NOW + timedelta(minutes=7)
    assert await _tick(restarted, hass, mid) == const.FLOOR_ENFORCE_WRITTEN
    held()
    # Quarter 2, EMS idle (no run, no own mode): the next hold row is held.
    nxt = NOW + timedelta(minutes=15)
    restarted.ems_live.current_row_start = nxt
    for minute in (15, 20, 25):
        await _tick(restarted, hass, NOW + timedelta(minutes=minute))
        held()
    # Quarter 3: the row is no longer a hold; the existing release applies.
    third = NOW + timedelta(minutes=30)
    restarted.ems_live.current_row_action = "charge"
    restarted.ems_live.current_row_start = third
    await _tick(restarted, hass, third)
    assert restarted._floor_hold is None
    assert restarted.hold_execution_record is None
    writes = fake.total_writes
    for minute in range(31, 40):
        result = await _tick(restarted, hass, NOW + timedelta(minutes=minute))
        assert result == const.FLOOR_ENFORCE_ABOVE_FLOOR
    assert fake.total_writes == writes
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0
