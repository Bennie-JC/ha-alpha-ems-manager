"""Under a guard inverter the EMS writes and renews no hold row (#3071).

Synthetic values only; the fake-inverter harness of the explicit-hold tests.
A hold row carries no value yet, so every row counts as a reserve-type hold.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DURATION,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
)

from .test_floor_enforcement_own_mode import NOW, _fake, _snapshot
from .test_floor_hold_explicit_row import _arm_own_hold, _row, _tick

# Registers the hold path must never write (D-0380): the persistent cutoff and
# the reserve registers go through other writers only.
_FORBIDDEN = (NUMBER_DISCHARGE_CUTOFF_SOC,)


def _guard(coord, value: bool) -> None:
    coord._inverter_guards_reserve = lambda: value


async def _own_hold_then_hold_row(hass):
    """A hold of ours stands (written in own mode); then the row becomes a hold."""
    fake = _fake(hass)
    coord = _row(hass)
    _arm_own_hold(coord)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    coord.ems_live.own_mode_active = False
    coord.ems_live.current_row_action = "hold"
    return fake, coord


async def test_guard_inverter_releases_an_own_hold_and_writes_no_new_one(
    hass: HomeAssistant,
) -> None:
    """AC-1 and AC-8: the active hold goes, nothing new is written."""
    fake, coord = await _own_hold_then_hold_row(hass)
    _guard(coord, True)
    for minute in range(1, 6):
        await _tick(coord, hass, NOW + timedelta(minutes=minute))
        assert coord._floor_hold is None
        assert fake.inverter_mode() != "dispatch"
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0
    # Released once: the later ticks write nothing at all.
    writes = fake.total_writes
    await _tick(coord, hass, NOW + timedelta(minutes=7))
    assert fake.total_writes == writes


async def test_guard_inverter_with_a_hold_row_and_no_hold_writes_nothing(
    hass: HomeAssistant,
) -> None:
    """AC-2, AC-5 and AC-7: no dispatch, no floor write, the house is fed."""
    fake = _fake(hass)
    coord = _row(hass, soc=82.0)
    _guard(coord, True)
    writes = fake.total_writes
    result = await _tick(coord, hass)
    assert result == const.FLOOR_ENFORCE_INVERTER_GUARDS
    assert fake.total_writes == writes
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"
    for name in _FORBIDDEN:
        assert fake.writes(name) == 0
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN


async def test_guard_inverter_releases_a_restored_own_dispatch(
    hass: HomeAssistant,
) -> None:
    """A dispatch left behind by a restart (no in-memory hold) is released."""
    fake, _first = await _own_hold_then_hold_row(hass)
    fresh = _row(hass)
    _guard(fresh, True)
    await _tick(fresh, hass, NOW + timedelta(minutes=1))
    assert fake.inverter_mode() != "dispatch"
    assert fresh._floor_hold is None


async def test_ems_fallback_writes_no_hold_for_a_hold_row(
    hass: HomeAssistant,
) -> None:
    """D-0387: without the inverter guard a hold row still writes nothing."""
    fake = _fake(hass)
    coord = _row(hass)
    _guard(coord, False)
    assert await _tick(coord, hass) == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    coord.ems_live.current_row_start = NOW + timedelta(minutes=15)
    await _tick(coord, hass, NOW + timedelta(minutes=20))
    assert fake.total_writes == 0
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"


async def test_outage_still_releases_under_a_guard_inverter(
    hass: HomeAssistant,
) -> None:
    """AC-4: the outage gate stops the hold and writes no new one."""
    fake, coord = await _own_hold_then_hold_row(hass)
    _guard(coord, True)
    coord._outage_active = True
    snap = _snapshot(hass)
    result = await coord._async_enforce_floor_hold(NOW + timedelta(minutes=1), snap)
    assert result == const.FLOOR_ENFORCE_OUTAGE
    assert fake.inverter_mode() != "dispatch"


@pytest.mark.parametrize("ownership", [const.OWNERSHIP_OWNED, const.OWNERSHIP_OWN_HOLD])
async def test_precondition_foreign_is_false_for_our_dispatch(
    hass: HomeAssistant, ownership
) -> None:
    """AC-6 at the preconditions site."""
    _fake(hass)
    coord = _row(hass)
    coord._ownership_now = lambda s, n: ownership
    snap = SimpleNamespace(dispatch_active=True, dispatch_duration_minutes=30.0)
    assert coord._hold_preconditions(NOW, snap)["dispatch_foreign"] is False


@pytest.mark.parametrize(
    "ownership",
    [const.OWNERSHIP_FOREIGN, const.OWNERSHIP_UNPROVEN, const.OWNERSHIP_RELEASING],
)
async def test_precondition_foreign_is_true_for_everything_else(
    hass: HomeAssistant, ownership
) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._ownership_now = lambda s, n: ownership
    snap = SimpleNamespace(dispatch_active=True, dispatch_duration_minutes=30.0)
    assert coord._hold_preconditions(NOW, snap)["dispatch_foreign"] is True


@pytest.mark.parametrize(
    ("ownership", "foreign"),
    [
        (const.OWNERSHIP_OWNED, False),
        (const.OWNERSHIP_OWN_HOLD, False),
        (const.OWNERSHIP_FOREIGN, True),
        (const.OWNERSHIP_UNPROVEN, True),
        (const.OWNERSHIP_RELEASING, True),
    ],
)
async def test_enforce_path_foreign_follows_the_ownership_helper(
    hass: HomeAssistant, ownership, foreign
) -> None:
    """AC-6 at the enforce-path site: no in-memory hold, an active dispatch."""
    _fake(hass)
    coord = _row(hass)
    _guard(coord, False)
    coord._ownership_now = lambda s, n: ownership
    snap = SimpleNamespace(
        dispatch_active=True,
        dispatch_duration_minutes=30.0,
        dispatch_setpoint_kw=0.0,
    )
    assert coord._floor_hold is None
    result = await coord._async_enforce_floor_hold(NOW, snap)
    assert (result == const.FLOOR_ENFORCE_NOT_OWNED) is foreign


async def test_guard_inverter_leaves_the_dead_man_duration_alone(
    hass: HomeAssistant,
) -> None:
    """AC-4 dead-man: the hold carries a duration; under a guard none is written."""
    fake, coord = await _own_hold_then_hold_row(hass)
    _guard(coord, False)
    assert fake.registers[DISPATCH_DURATION] > 0
    assert fake.writes(DISPATCH_DURATION) > 0
    _guard(coord, True)
    await _tick(coord, hass, NOW + timedelta(minutes=1))  # releases the hold
    released = fake.writes(DISPATCH_DURATION)
    for minute in range(2, 8):
        await _tick(coord, hass, NOW + timedelta(minutes=minute))
    assert fake.writes(DISPATCH_DURATION) == released
