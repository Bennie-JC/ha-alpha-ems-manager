"""While the own floor hold is released a volatile cutoff stays at the reserve (#2440).

Synthetic values only. The power-0 hold is released well above the floor, so the
dispatch cutoff register is the physical guard at the reserve. It is set to
``_safe_dispatch_cutoff(wanted)``: never below the read-back inverter cutoff,
nothing written without a read-back, and the persistent cutoff is never touched.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    released_cutoff_write_needed,
)

from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)
from .test_floor_hold_release_above_floor import FAR_ABOVE
from .test_floor_hold_restart_plan_floor import _recording


def _writes(written) -> list[float]:
    return [
        s.value
        for steps in written
        for s in steps
        if s.entity_id == DISPATCH_CUTOFF_SOC
    ]


def _rig(hass, reserve, cutoff):
    fake = _fake(hass)
    fake.inverter_cutoff = cutoff
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, reserve)
    coord._read_soc_percent = lambda: FAR_ABOVE
    return fake, coord


@pytest.mark.parametrize("cutoff", [8.0, 10.0, 12.0])
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_released_register_is_held_at_the_reserve_never_below_cutoff(
    hass: HomeAssistant, reserve, floor, cutoff
) -> None:
    fake, coord = _rig(hass, reserve, cutoff)
    written = _recording(coord)
    await coord._async_guard_released_floor(NOW, _snapshot(hass))
    expected = max(floor, int(cutoff))
    assert _writes(written) == [float(expected)]
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(expected)
    assert expected >= cutoff
    assert not any(
        s.entity_id == NUMBER_DISCHARGE_CUTOFF_SOC for steps in written for s in steps
    )
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"
    # Already at the target: no write on the next tick.
    again = _recording(coord)
    await coord._async_guard_released_floor(NOW, _snapshot(hass))
    assert again == []


async def test_a_raised_reserve_wins_over_a_lower_register(
    hass: HomeAssistant,
) -> None:
    fake, coord = _rig(hass, _STATES[2].values[0], 10.0)
    fake.write(DISPATCH_CUTOFF_SOC, 11.0)
    await coord._async_guard_released_floor(NOW, _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 31.0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_pending_readback_writes_nothing_and_notes_it(
    hass: HomeAssistant, reserve, floor
) -> None:
    _fake_, coord = _rig(hass, reserve, None)  # entity exists, state unavailable
    written = _recording(coord)
    await coord._async_guard_released_floor(NOW, _snapshot(hass))
    assert written == []
    assert coord._control_events[0]["state"] == "no_readback"
    assert coord._control_events[0]["branch"] == "released_floor"


async def test_a_running_dispatch_is_never_touched(hass: HomeAssistant) -> None:
    _fake_, coord = _rig(hass, _STATES[0].values[0], 10.0)
    snapshot = _snapshot(hass)
    object.__setattr__(snapshot, "dispatch_active", True)
    written = _recording(coord)
    await coord._async_guard_released_floor(NOW, snapshot)
    assert written == []


async def test_an_own_hold_in_memory_is_not_fought(hass: HomeAssistant) -> None:
    _fake_, coord = _rig(hass, _STATES[0].values[0], 10.0)
    coord._floor_hold = (11, NOW)
    written = _recording(coord)
    await coord._async_guard_released_floor(NOW, _snapshot(hass))
    assert written == []


def test_pure_write_decision() -> None:
    assert not released_cutoff_write_needed(register_percent=11, target_percent=None)
    assert not released_cutoff_write_needed(register_percent=11, target_percent=11)
    assert released_cutoff_write_needed(register_percent=10, target_percent=11)
    assert released_cutoff_write_needed(register_percent=None, target_percent=11)
