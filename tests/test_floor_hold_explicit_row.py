"""An explicit LP ``hold`` row never writes or renews a dispatch (D-0387, #3076).

Synthetic values only; the fake-inverter harness of the other floor tests.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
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


@pytest.mark.parametrize(
    "guard", [False, True], ids=["ems_fallback_or_none", "inverter"]
)
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_explicit_hold_row_writes_nothing_under_any_guard(
    hass: HomeAssistant, reserve, floor, guard
) -> None:
    fake = _fake(hass)
    coord = _row(hass, reserve)
    coord._inverter_guards_reserve = lambda: guard
    expected = (
        const.FLOOR_ENFORCE_INVERTER_GUARDS
        if guard
        else const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    )
    for minute in range(0, 5):
        assert await _tick(coord, hass, NOW + timedelta(minutes=minute)) == expected
    assert fake.total_writes == 0
    assert fake.inverter_mode() != "dispatch"
    assert coord._floor_hold is None
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN


async def test_explicit_hold_row_at_the_floor_writes_nothing_enforce_site(
    hass: HomeAssistant,
) -> None:
    # SoC at the floor: decide_lp_floor_hold would write, only the enforce gate
    # for an explicit hold row keeps it from doing so.
    fake = _fake(hass)
    coord = _row(hass, soc=31.0)
    assert await _tick(coord, hass) == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert fake.total_writes == 0
    assert coord._floor_hold is None


async def test_enforce_site_releases_an_own_dispatch_left_behind(
    hass: HomeAssistant,
) -> None:
    fake, _before = await _own_mode_hold(hass, _reserve(10, 30))
    assert fake.inverter_mode() == "dispatch"
    # A restart lost the in-memory claim; the dispatch of ours still runs.
    fresh = _row(hass, soc=80.0)
    assert await _tick(fresh, hass) == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN
    assert fake.inverter_mode() != "dispatch"


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_renewal_site_releases_instead_of_renewing_for_a_hold_row(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake, coord = await _own_mode_hold(hass, reserve)
    # The row turns into an explicit hold row while the hold of ours stands and
    # is still needed (SoC unknown keeps the protection): it is released.
    coord.ems_live.own_mode_active = False
    coord.ems_live.current_row_action = "hold"
    later = NOW + timedelta(minutes=2)
    coord._refresh_explicit_hold_row(later, _snapshot(hass))
    assert coord._explicit_hold_row_now is True
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"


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
    fake, coord, snap = await _precondition_off_names(hass, name)
    writes = fake.total_writes
    assert await _tick(coord, hass, snap=snap) == reason
    assert fake.total_writes == writes
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN


async def test_hold_execution_record_lifecycle(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    assert coord.hold_execution_record is None
    await _tick(coord, hass)
    assert coord.hold_execution_record == HoldExecutionRecord(
        quarter_start=iso_utc(NOW),
        decision=DECISION_MODEL_SELF_CONSUME,
        reason=const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN,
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


_BOUNDARY = NOW + timedelta(minutes=15)


async def test_stale_hold_row_at_quarter_start_keeps_the_flag_and_writes_nothing(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _row(hass)
    await _tick(coord, hass, NOW + timedelta(minutes=14, seconds=30))
    await _tick(coord, hass, _BOUNDARY + timedelta(seconds=7))
    assert coord._explicit_hold_row_now is True
    assert fake.total_writes == 0


async def test_the_grace_is_bounded(hass: HomeAssistant) -> None:
    coord = _row(hass)
    _fake(hass)
    await _tick(coord, hass, NOW + timedelta(minutes=14, seconds=30))
    window = coord_mod._HOLD_ROW_REFRESH_GRACE_S
    await _tick(coord, hass, _BOUNDARY + timedelta(seconds=window - 1))
    assert coord._explicit_hold_row_now is True
    await _tick(coord, hass, _BOUNDARY + timedelta(seconds=window))
    assert coord._explicit_hold_row_now is False


async def test_confirmed_outage_gets_no_grace(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _row(hass)
    await _tick(coord, hass, NOW + timedelta(minutes=14, seconds=30))
    coord._outage_confirmed = True
    coord._refresh_explicit_hold_row(_BOUNDARY + timedelta(seconds=7), _snapshot(hass))
    assert coord._explicit_hold_row_now is False
    assert coord.hold_execution_record is None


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
