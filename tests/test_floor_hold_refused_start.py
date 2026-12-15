"""A start that commands nothing never keeps the floor hold away (#2113).

Synthetic values only: a plan floor of 22 % rounds to a 23 % write floor, the SoC
is 21 %, the inverter cutoff reads 4 %. The quarter decision is a charge whose
start did not run, so nothing commands the battery below the floor:

A. the start was refused (the cooldown, or any refusal): no record, nothing
   runs. The decision's planned power used to keep the hold away
   (``step_not_hold``); only a running own dispatch, read back, does now.
B. the start's own write raised (B1) or its fields did not read back after the
   retry (B2): the run's record stays, nothing runs. That record used to read
   as busy, so the enforcement and the tick skipped the hold.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    REASON_ABOVE_FLOOR,
    REASON_STEP_NOT_HOLD,
)

from .test_floor_enforcement_own_mode import NOW, _fake
from .test_floor_enforcement_own_mode import _snapshot as _snap
from .test_floor_hold_gap import (
    FLOOR,
    SOC,
    _arm_own_charge,
    _assert_hold,
    _lp,
    _run,
    _tick_ready,
)
from .test_floor_hold_owner_marker import _real_ownership

#: The recovery charge the quarter decision executes (kW, unsigned).
CHARGE_KW = 3.0
RECORD = {"run_id": "run-1"}


def _recovery(hass, *, soc=SOC):
    """LP steering, the decision a recovery charge, the SoC below the floor."""
    coord = _lp(hass, kw=CHARGE_KW, executed=CHARGE_KW, soc=soc)
    coord.entry = SimpleNamespace(data={}, options={})
    coord._carried = _run(opens=NOW)
    return coord


async def _enforce(coord, hass):
    return await coord._async_enforce_floor_hold(NOW, _snap(hass))


# --- A. a refused start: no record, nothing runs ------------------------------


async def test_a_refused_charge_start_below_the_floor_gets_the_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)
    assert coord._floor_hold == (FLOOR, NOW)


async def test_a_running_own_charge_is_never_overwritten_by_the_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass)
    await _arm_own_charge(hass, -CHARGE_KW)
    writes = fake.total_writes
    assert await _enforce(coord, hass) == REASON_STEP_NOT_HOLD
    assert fake.total_writes == writes
    assert fake.read_back()[DISPATCH_POWER] == -CHARGE_KW
    assert coord._floor_hold is None


async def test_above_the_floor_a_refused_start_gets_no_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass, soc=float(FLOOR) + 1.0)
    assert await _enforce(coord, hass) == REASON_ABOVE_FLOOR
    assert fake.total_writes == 0


# --- B. the start's write failed: the record stays, nothing runs --------------


def _staged_start(coord) -> dict:
    """Wire the real staged send for a recovery charge start; return the report."""
    stage_one = plan_marker_claim()
    stage_two = plan_dispatch_arm(
        mode=2, power_kw=-CHARGE_KW, cutoff_soc_percent=FLOOR, duration_minutes=20
    )
    coord._execution_lock = asyncio.Lock()
    coord._executing_intent = lambda: const.EXECUTION_INTENT_GRID_CHARGE
    coord.own_contexts = None
    coord._dry_run_commands = 0
    coord._note_write_timing = lambda *a, **k: None
    coord._claim_authority = lambda run: SimpleNamespace(run_id=run.run_id)

    def write_record(claim, command, snapshot, now):
        coord.store.execution_record = dict(RECORD)

    coord._write_execution_record = write_record
    coord._pending_commands = (*stage_one, *stage_two)
    coord._pending_stage_one = stage_one
    coord._pending_stage_two = stage_two
    coord._pending_verify = const.EXECUTION_VERIFY_MARKER_ON
    coord._pending_verify_stage_two = const.EXECUTION_VERIFY_DISPATCH_FIELDS
    coord._pending_activates = True
    coord._pending_is_reset = False
    coord._pending_command = None
    coord._pending_snapshot = None
    # An authorised start: only a landed one may arm the start cooldown.
    coord._pending_starts_or_increases = True
    coord._last_start_write = None
    return {
        "authorization": {"authorized": True},
        "commands_planned": len(coord._pending_commands),
        "execution": {"result": {}},
    }


def _failing_stage_two(monkeypatch, fake, how: str) -> None:
    """Make the stage-two write raise (B1) or never land (B2)."""
    real = coord_mod.async_execute

    async def execute(hass, steps, **kwargs):
        if any(step.entity_id == DISPATCH_ENABLE for step in steps):
            if how == "raises":
                raise RuntimeError("synthetic write failure")
            fake.ignore_writes = True
        return await real(hass, steps, **kwargs)

    monkeypatch.setattr(coord_mod, "async_execute", execute)


@pytest.mark.parametrize("how", ["raises", "fields_unverified"])
async def test_a_failed_start_leaves_its_record_and_the_hold_is_written(
    hass: HomeAssistant, monkeypatch, how
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass)
    report = _staged_start(coord)
    _failing_stage_two(monkeypatch, fake, how)
    await coord._async_dispatch(report, NOW)
    fake.ignore_writes = False
    # The send site's own outcome: the record stays, nothing runs.
    assert report["state"] == const.CONTROL_STATE_ERROR
    assert coord.store.execution_record == RECORD
    assert fake.inverter_mode() != "dispatch"
    assert coord._last_start_write is None
    # Not busy: the hold is written and its claim replaces the leftover record.
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)
    assert coord.store.execution_record is None
    assert coord._floor_hold == (FLOOR, NOW)
    _real_ownership(coord)
    assert coord._ownership_now(_snap(hass), NOW) == const.OWNERSHIP_OWN_HOLD


@pytest.mark.parametrize("how", ["raises", "fields_unverified"])
async def test_the_tick_writes_the_hold_after_a_failed_start(
    hass: HomeAssistant, monkeypatch, how
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass)
    report = _staged_start(coord)
    _failing_stage_two(monkeypatch, fake, how)
    await coord._async_dispatch(report, NOW)
    fake.ignore_writes = False
    assert coord.store.execution_record == RECORD
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert coord.store.execution_record is None
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


async def test_a_record_whose_charge_runs_stays_busy(hass: HomeAssistant) -> None:
    """Counter-proof: a record beside a running own charge is never replaced."""
    fake = _fake(hass)
    coord = _recovery(hass)
    await _arm_own_charge(hass, -CHARGE_KW)
    coord.store.execution_record = dict(RECORD)
    writes = fake.total_writes
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_BUSY
    assert fake.total_writes == writes
    assert coord.store.execution_record == RECORD
    assert fake.read_back()[DISPATCH_POWER] == -CHARGE_KW
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(FLOOR)


async def test_above_the_floor_a_leftover_record_gets_no_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _recovery(hass, soc=float(FLOOR) + 1.0)
    coord.store.execution_record = dict(RECORD)
    assert await _enforce(coord, hass) == REASON_ABOVE_FLOOR
    assert fake.total_writes == 0
    assert coord.store.execution_record == RECORD
