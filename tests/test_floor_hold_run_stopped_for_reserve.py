"""A running run is stopped when the reserve rises above its cutoff (synthetic).

A run keeps the cutoff it was armed with. When the wanted floor rises above it
and SoC is within the re-arm margin of the wanted floor, the run is stopped with
the existing volatile stop so the floor hold takes over on the next tick. A
lowered floor, an equal floor or a SoC far above the margin change nothing.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    plan_dispatch_stop,
)

from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _coordinator,
    _reserve,
)
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot
from .test_floor_hold_gap import _arm_own_charge
from .test_floor_hold_reserve_floor import _fake_at_readback

RAISED = 41  # ceil(40) + 1
OLD_CUTOFF = 31

# Reserve off (the manual minimum is the floor), on-not-raised (the plan floor
# decides) and on-raised (the emergency reserve above the manual minimum): the
# policy floor (configured minimum) and the write floor are set apart.
_STATES = [
    pytest.param(_reserve(40, None), id="off"),
    pytest.param(_reserve(40, 40.0), id="on-not-raised"),
    pytest.param(_reserve(30, 40.0), id="on-raised"),
]


async def _running(hass, reserve, *, soc, recorded):
    fake = _fake_at_readback(hass)
    coord = _coordinator(hass, reserve)
    await _arm_own_charge(hass, kw=3.0)
    coord.store.execution_record = {"cutoff_soc_percent": recorded}
    coord._read_soc_percent = lambda: soc
    coord.persistent_writes = []
    coord.stops = []

    async def stop(now, snapshot, reason, *, scope, own_sequence=False):
        # Stands in for the real volatile stop: the physical stop, the record gone.
        coord.stops.append((reason, scope))
        landed = await coord._async_send_locked(
            plan_dispatch_stop(),
            now=now,
            verify=const.EXECUTION_VERIFY_DISPATCH_INACTIVE,
        )
        coord.store.execution_record = None
        return landed

    coord._async_stop_dispatch = stop
    return fake, coord


@pytest.mark.parametrize("reserve", _STATES)
async def test_raised_floor_stops_the_run_and_the_hold_takes_over(
    hass: HomeAssistant, reserve
) -> None:
    """AC-1, AC-4, AC-5, AC-7: stop, then a 0 kW hold; no discharge at the floor."""
    fake, coord = await _running(hass, reserve, soc=42, recorded=OLD_CUTOFF)
    assert coord._floor_hold_percent() == RAISED
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_RUN_STOPPED_FOR_RESERVE
    assert len(coord.stops) == 1 and coord.stops[0][1] == const.STOP_SCOPE_ROW
    assert coord.floor_hold_report()["last_reason"] == result
    # Next tick: the hold is written at the new floor, power 0.
    later = NOW.replace(minute=1)
    assert (
        await coord._async_enforce_floor_hold(later, _own_snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    registers = fake.read_back()
    assert registers[DISPATCH_POWER] == 0.0  # 1 kW house load: no discharge
    assert registers[DISPATCH_CUTOFF_SOC] == float(RAISED)
    assert registers[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()
    # The cutoff written is never below the inverter's own and never persistent.
    assert fake.inverter_cutoff == 10.0
    written = {entity for entity, _ in fake.write_log}
    assert written <= _DISPATCH_ENTITIES  # no persistent setting is written
    assert coord.floor_hold_report()["last_reason"] == const.FLOOR_ENFORCE_WRITTEN


@pytest.mark.parametrize("reserve", _STATES)
async def test_a_lowered_floor_never_changes_a_running_run(
    hass: HomeAssistant, reserve
) -> None:
    """AC-2: the wanted floor is below the run's cutoff."""
    fake, coord = await _running(hass, reserve, soc=42, recorded=60)
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_BUSY
    assert coord.stops == [] and fake.total_writes == writes
    assert coord.store.execution_record == {"cutoff_soc_percent": 60}


@pytest.mark.parametrize("reserve", _STATES)
@pytest.mark.parametrize(
    ("recorded", "soc"),
    [
        pytest.param(RAISED, 42, id="floor-equals-cutoff"),
        pytest.param(OLD_CUTOFF, 90, id="soc-above-margin"),
        pytest.param(None, 42, id="no-recorded-cutoff"),
    ],
)
async def test_no_stop_without_a_raise_or_far_above_the_margin(
    hass: HomeAssistant, reserve, recorded, soc
) -> None:
    """AC-3: nothing changes and the result stays BUSY."""
    fake, coord = await _running(hass, reserve, soc=soc, recorded=recorded)
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_BUSY
    assert coord.stops == [] and fake.total_writes == writes
    assert coord.floor_hold_report()["last_reason"] == const.FLOOR_ENFORCE_BUSY


async def test_a_stop_that_does_not_verify_keeps_the_run_busy(
    hass: HomeAssistant,
) -> None:
    _, coord = await _running(hass, _reserve(40, 40.0), soc=42, recorded=31)

    async def failed(*args, **kwargs):
        return False

    coord._async_stop_dispatch = failed
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_BUSY
    assert coord._floor_hold is None


async def test_the_stop_goes_through_the_real_helper_scope_row(
    hass: HomeAssistant,
) -> None:
    """The helper is the existing one, called at row scope with a known reason."""
    _, coord = await _running(hass, _reserve(40, 40.0), soc=42, recorded=31)
    calls = []

    async def spy(now, snapshot, reason, *, scope, own_sequence=False):
        calls.append((reason, scope))
        return True

    coord._async_stop_dispatch = spy
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert calls == [(const.EXECUTION_STOP_STAGE_A_HOLD, const.STOP_SCOPE_ROW)]
