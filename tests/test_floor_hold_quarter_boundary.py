"""Our own floor hold stays ours at a quarter boundary (#2113 repair).

Synthetic values only. A hold step (or a restored hold) has no executing intent,
so the read-back has no expected sign. The ownership rule must still call the
exact read-back match of our recorded hold ``own_hold``, never ``foreign``,
whatever the next plan step is. The real ``_evidence_for`` / ``_ownership_now``
run here, against the FakeAlphaEss registers.

Every hold write claims the owner marker (#2113), so a dispatch that is not our
exact hold reads ``unproven`` (our marker, nothing that proves the dispatch) and
``foreign`` once the marker is gone. Neither is ever ``own_hold``.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STATE_INHIBITED,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_UNPROVEN,
    decide,
    measure_progress,
)

from .test_floor_enforcement_lp_steering import _lp
from .test_floor_enforcement_own_mode import NOW, _fake, _reserve, _snapshot


def _real_ownership(coord) -> None:
    """Drop the harness override so the real ownership rule runs."""
    del coord._ownership_now
    coord._plan = None
    coord._release_receipt = None


def _decide(evidence):
    return decide(
        mode_executes=True,
        mode_off=False,
        targets=(),
        now=NOW,
        evidence=evidence,
        progress=measure_progress(accumulated_kwh=None, soc_delta_kwh=None),
    )


def _assert_not_ours(hass: HomeAssistant, fake, coord, now) -> None:
    """Not our exact hold: ``unproven`` with our marker on, ``foreign`` without."""
    assert fake.owner_marker is True
    assert coord._ownership_now(_snapshot(hass), now) == OWNERSHIP_UNPROVEN
    fake.write(BOOLEAN_EXECUTION_OWNER, False)
    assert coord._ownership_now(_snapshot(hass), now) == OWNERSHIP_FOREIGN


async def _held(hass: HomeAssistant):
    fake = _fake(hass)
    coord = _lp(hass, _reserve(10, 30), soc=31.0)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    _real_ownership(coord)
    return fake, coord


async def test_the_lp_hold_is_own_hold_at_the_quarter_boundary(
    hass: HomeAssistant,
) -> None:
    _, coord = await _held(hass)
    boundary = NOW + timedelta(minutes=18)
    snap = _snapshot(hass)
    assert snap.owner_marker is True  # the hold claimed the marker (#2113)
    assert coord._executing_intent() is None  # a hold step has no intent
    evidence = coord._evidence_for(snap, boundary)
    assert evidence.own_floor_hold is True
    assert coord._ownership_now(snap, boundary) == const.OWNERSHIP_OWN_HOLD
    decision = _decide(evidence)
    assert decision.ownership == const.OWNERSHIP_OWN_HOLD
    assert decision.inhibit_reason != "foreign_dispatch"
    assert decision.state != EXECUTION_STATE_INHIBITED


async def test_a_planned_charge_after_our_hold_is_not_inhibited_and_lands(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _held(hass)
    boundary = NOW + timedelta(minutes=18)
    snap = _snapshot(hass)
    # The charge quarter is not admitted yet: no run, no intent, hold in memory.
    assert coord._ownership_now(snap, boundary) == const.OWNERSHIP_OWN_HOLD
    assert _decide(coord._evidence_for(snap, boundary)).state != (
        EXECUTION_STATE_INHIBITED
    )
    # The run is admitted: the hold stays in memory until the run arms, so the
    # start is decided against our own hold, never a foreign dispatch.
    coord._carried = SimpleNamespace(
        intent=const.EXECUTION_INTENT_GRID_CHARGE,
        run_id="r",
        actionable_at=lambda now: True,
    )
    await coord._async_renew_floor_hold(boundary, snap)
    assert coord._floor_hold is not None
    assert coord._ownership_now(snap, boundary) == const.OWNERSHIP_OWN_HOLD
    cutoff = fake.read_back()[DISPATCH_CUTOFF_SOC]
    steps = plan_dispatch_arm(
        mode=2, power_kw=-3.0, cutoff_soc_percent=int(cutoff), duration_minutes=20
    )
    assert await coord._async_send_locked(steps, now=boundary, verify=None)
    registers = fake.read_back()
    assert registers[DISPATCH_POWER] == -3.0
    assert registers[DISPATCH_CUTOFF_SOC] >= cutoff  # never below the read-back
    # The arm records the run: the hold is released from memory.
    coord.store.execution_record = {"run_id": "r"}
    await coord._async_renew_floor_hold(boundary, snap)
    assert coord._floor_hold is None


async def test_a_restored_hold_is_own_hold_at_the_boundary(
    hass: HomeAssistant,
) -> None:
    _, coord = await _held(hass)
    persisted = dict(coord.store.floor_hold)
    # A restart: the in-memory hold is gone, the record is restored from storage.
    coord._floor_hold = None
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=persisted, schedule_save=lambda: None
    )
    snap = _snapshot(hass)
    assert coord._ownership_now(snap, NOW + timedelta(minutes=5)) == (
        OWNERSHIP_UNPROVEN
    )
    coord._restore_floor_hold(NOW + timedelta(minutes=5))
    assert coord._floor_hold is not None
    boundary = NOW + timedelta(minutes=18)
    assert coord._ownership_now(snap, boundary) == const.OWNERSHIP_OWN_HOLD
    assert _decide(coord._evidence_for(snap, boundary)).inhibit_reason != (
        "foreign_dispatch"
    )


async def test_a_restored_hold_past_its_deadman_stays_foreign(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _held(hass)
    persisted = dict(coord.store.floor_hold)
    coord._floor_hold = None
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=persisted, schedule_save=lambda: None
    )
    coord._restore_floor_hold(NOW + timedelta(minutes=60))
    assert coord._floor_hold is None
    _assert_not_ours(hass, fake, coord, NOW)


@pytest.mark.parametrize("cutoff", [5.0, 99.0])
async def test_a_different_cutoff_stays_foreign(
    hass: HomeAssistant, cutoff: float
) -> None:
    fake, coord = await _held(hass)
    fake.write(DISPATCH_CUTOFF_SOC, cutoff)
    _assert_not_ours(hass, fake, coord, NOW)


async def test_a_nonzero_setpoint_stays_foreign(hass: HomeAssistant) -> None:
    fake, coord = await _held(hass)
    fake.write(DISPATCH_POWER, -2.0)
    _assert_not_ours(hass, fake, coord, NOW)


async def test_no_record_means_foreign(hass: HomeAssistant) -> None:
    fake, coord = await _held(hass)
    coord._floor_hold = None
    _assert_not_ours(hass, fake, coord, NOW)
