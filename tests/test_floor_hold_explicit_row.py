"""An explicit LP ``hold`` row above the floor gets the volatile power-0 hold (#2629).

Synthetic values only; the fake-inverter harness of the other floor tests.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
    DECISION_WRITE_HOLD,
    HoldExecutionRecord,
)
from custom_components.alpha_ems_manager.ems_plan_view import iso_utc
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import (
    _STATES,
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


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_above_floor_writes_power_zero_hold(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _row(hass, reserve)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    registers = fake.read_back()
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert fake.inverter_mode() == "dispatch"
    # AC-2: the persistent cutoff register is never written.
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_cutoff_is_max_of_write_floor_and_inverter_cutoff(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 45.0
    fake.publish_inverter_cutoff()
    coord = _row(hass, reserve)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == max(float(floor), 45.0)
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


async def test_explicit_hold_cutoff_uses_the_write_floor_not_the_policy_floor(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    reserve = _reserve(10, 30)  # policy floor 10, write floor 30
    coord = _row(hass, reserve)
    await _tick(coord, hass)
    assert reserve.effective_min_soc_percent != reserve.write_floor_percent
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 31.0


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


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("control_off", const.FLOOR_ENFORCE_NOT_LIVE),
        ("no_readback", const.FLOOR_ENFORCE_NO_READBACK),
        ("cutoff_pending", const.FLOOR_ENFORCE_NO_READBACK),
        ("foreign", const.FLOOR_ENFORCE_NOT_OWNED),
        ("run", const.FLOOR_ENFORCE_BUSY),
    ],
)
async def test_explicit_hold_each_failing_precondition_writes_nothing(
    hass: HomeAssistant, name, reason
) -> None:
    fake = _fake(hass)
    coord = _row(hass)
    snap = await _precondition_off(coord, hass, fake, name)
    writes = fake.total_writes
    assert await _tick(coord, hass, snap=snap) == reason
    assert fake.total_writes == writes
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == reason


async def test_explicit_hold_is_not_released_by_hysteresis_and_releases_after_the_row_changes(  # noqa: E501
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _row(hass)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    # Well above the release margin: the hold stays while the row is a hold.
    for minute in range(1, 40):
        coord.ems_live.current_row_start = NOW + timedelta(minutes=minute // 15 * 15)
        await _tick(coord, hass, NOW + timedelta(minutes=minute))
        assert coord._floor_hold is not None
        assert fake.inverter_mode() == "dispatch"
    # The row stops being a hold: the existing release applies, once.
    coord.ems_live.current_row_action = "charge"
    coord.ems_live.current_row_start = NOW + timedelta(minutes=30)
    later = NOW + timedelta(minutes=40)
    await _tick(coord, hass, later)
    assert coord._floor_hold is None
    assert coord.hold_execution_record is None
    writes = fake.total_writes
    for minute in range(41, 50):
        result = await _tick(coord, hass, NOW + timedelta(minutes=minute))
        assert result == const.FLOOR_ENFORCE_ABOVE_FLOOR
    assert fake.total_writes == writes
    assert coord._floor_hold is None


async def test_explicit_hold_restart_and_expiry(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _row(hass)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    # A restart in the middle: the in-memory hold is gone, the row still holds.
    fresh = _row(hass)
    again = NOW + timedelta(minutes=1)
    assert await _tick(fresh, hass, again) == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    # An expired dispatch is written again.
    fake.elapsed_minutes = float(fake.registers[DISPATCH_DURATION]) + 1.0
    assert fake.inverter_mode() != "dispatch"
    later = NOW + timedelta(minutes=40)
    await _tick(fresh, hass, later)
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_POWER] == 0.0
    # A missing plan: no row, no write, a reason (the native mode is modelled).
    gone = _row(hass, action=None, start=None)
    stopped = fake.total_writes
    assert await _tick(gone, hass, later) == const.FLOOR_ENFORCE_ABOVE_FLOOR
    assert fake.total_writes == stopped
    assert gone.hold_execution_record is None


async def test_hold_execution_record_lifecycle(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    assert coord.hold_execution_record is None
    await _tick(coord, hass)
    assert coord.hold_execution_record == HoldExecutionRecord(
        quarter_start=iso_utc(NOW),
        decision=DECISION_WRITE_HOLD,
        reason=const.FLOOR_ENFORCE_WRITTEN,
    )
    # The quarter changes: the record is replaced.
    nxt = NOW + timedelta(minutes=15)
    coord.ems_live.current_row_start = nxt
    await _tick(coord, hass, nxt)
    assert coord.hold_execution_record.quarter_start == iso_utc(nxt)
    # A row that is not a hold clears it.
    coord.ems_live.current_row_action = "discharge"
    coord._refresh_explicit_hold_row(nxt, _snapshot(hass))
    assert coord.hold_execution_record is None
    # A restart starts with None until the next tick.
    fresh = _row(hass)
    assert fresh.hold_execution_record is None
    fresh._refresh_explicit_hold_row(NOW, _snapshot(hass))
    assert fresh.hold_execution_record is not None


async def test_a_stale_row_is_not_an_explicit_hold(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._refresh_explicit_hold_row(NOW + timedelta(minutes=16), _snapshot(hass))
    assert coord.hold_execution_record is None
    assert coord._explicit_hold_row_now is False


# -- quarter-boundary grace while the LP row is stale (#2899) -----------------


async def test_hold_flag_kept_just_after_boundary_until_row_refreshed(
    hass: HomeAssistant,
) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._refresh_explicit_hold_row(NOW, _snapshot(hass))
    assert coord._explicit_hold_row_now is True
    boundary = NOW + timedelta(minutes=15, seconds=6)
    coord._refresh_explicit_hold_row(boundary, _snapshot(hass))
    assert coord._explicit_hold_row_now is True
    # The runner refreshes the row for the new quarter: normal evaluation.
    coord.ems_live.current_row_start = NOW + timedelta(minutes=15)
    coord._refresh_explicit_hold_row(boundary, _snapshot(hass))
    assert coord._explicit_hold_row_now is True
    coord.ems_live.current_row_action = "discharge"
    coord._refresh_explicit_hold_row(boundary, _snapshot(hass))
    assert coord._explicit_hold_row_now is False


async def test_hold_flag_grace_is_bounded(hass: HomeAssistant) -> None:
    from custom_components.alpha_ems_manager import coordinator as cm

    _fake(hass)
    coord = _row(hass)
    coord._refresh_explicit_hold_row(NOW, _snapshot(hass))
    late = NOW + timedelta(minutes=15, seconds=cm._HOLD_ROW_REFRESH_GRACE_SECONDS + 1)
    coord._refresh_explicit_hold_row(late, _snapshot(hass))
    assert coord._explicit_hold_row_now is False


async def test_confirmed_outage_gets_no_grace(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    coord._refresh_explicit_hold_row(NOW, _snapshot(hass))
    coord._outage_confirmed = True
    coord._refresh_explicit_hold_row(
        NOW + timedelta(minutes=15, seconds=6), _snapshot(hass)
    )
    assert coord._explicit_hold_row_now is False


async def test_no_grace_when_previous_row_was_not_a_hold(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass, action="discharge")
    coord._refresh_explicit_hold_row(NOW, _snapshot(hass))
    coord._refresh_explicit_hold_row(
        NOW + timedelta(minutes=15, seconds=6), _snapshot(hass)
    )
    assert coord._explicit_hold_row_now is False


# -- the renewal path at the boundary (#2899), over the reserve states --------

_FLOOR = 11
_CUTOFF = 10.0


def _boundary_rig(hass, reserve):
    coord = _row(hass, reserve)
    # Written recently, so no renewal is due: any send is a release.
    coord._floor_hold = (_FLOOR, NOW + timedelta(minutes=14))
    coord._set_floor_hold = lambda value: setattr(coord, "_floor_hold", value)
    coord._run_owns_battery = lambda now, snapshot: False
    coord._held_floor_percent = lambda: _FLOOR
    # Well above the floor: only the explicit hold row keeps the hold alive.
    coord._floor_hold_needed_now = lambda wanted, holding: False
    coord._resting_cutoff = lambda snapshot: _CUTOFF
    coord._discharge_cutoff_readback = lambda: _CUTOFF
    coord._inverter_cutoff_pending = lambda: False
    coord._safe_dispatch_cutoff = lambda wanted: wanted
    coord._release_receipt = None
    coord._outage_active = False
    coord._outage_confirmed = False
    coord.sent = []

    async def send(steps, *, now, verify, intent=None):
        coord.sent.append(tuple(steps))
        return True

    coord._async_send_locked = send
    coord._refresh_explicit_hold_row(NOW, _snapshot(hass))
    assert coord._explicit_hold_row_now is True
    return coord


async def _renew_at(coord, hass, when):
    coord._refresh_explicit_hold_row(when, _snapshot(hass))
    snap = SimpleNamespace(dispatch_active=True, dispatch_timer_finishes_at=None)
    await coord._async_renew_floor_hold(when, snap)


def _written_cutoffs(coord):
    return [
        float(step.value)
        for steps in coord.sent
        for step in steps
        if step.value is not None and DISPATCH_CUTOFF_SOC in str(step)
    ]


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_stale_row_at_boundary_sends_nothing_and_hold_stays(
    hass: HomeAssistant, reserve, floor
) -> None:
    _fake(hass)
    coord = _boundary_rig(hass, reserve)
    await _renew_at(coord, hass, NOW + timedelta(minutes=15, seconds=7))
    assert coord._floor_hold is not None
    # No stop and no resting cleanup (nor any other write) goes out.
    assert coord.sent == []
    assert coord._release_receipt is None
    assert all(c >= _CUTOFF for c in _written_cutoffs(coord))


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize("case", ["non_hold_row", "after_window", "outage"])
async def test_hold_is_released_when_row_is_not_a_hold_window_over_or_outage(
    hass: HomeAssistant, reserve, floor, case
) -> None:
    from custom_components.alpha_ems_manager import coordinator as cm

    _fake(hass)
    coord = _boundary_rig(hass, reserve)
    when = NOW + timedelta(minutes=15, seconds=7)
    if case == "non_hold_row":
        coord.ems_live.current_row_start = NOW + timedelta(minutes=15)
        coord.ems_live.current_row_action = "discharge"
    elif case == "after_window":
        when = NOW + timedelta(
            minutes=15, seconds=cm._HOLD_ROW_REFRESH_GRACE_SECONDS + 1
        )
    else:
        coord._outage_confirmed = True
    await _renew_at(coord, hass, when)
    assert coord._floor_hold is None
    assert coord.sent, "the stop and the resting cleanup went out"
    assert _written_cutoffs(coord) == [_CUTOFF]
