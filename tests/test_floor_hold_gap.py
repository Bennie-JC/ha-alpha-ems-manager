"""The floor hold below the reserve floor: two gaps closed (#2113).

Synthetic values only. A plan floor of 22 % rounds to a 23 % write floor; the
SoC is 21 %, below it. Two states used to keep the hold away:

1. the LP step at ``now`` is a tiny charge (0.064 kW) below the minimum
   delivery, which the quarter decision never executes;
2. a run is admitted but has not armed: its window has not opened yet, or it
   has opened and the run commands nothing (no run record).

Neither commands the battery, so the volatile floor hold (mode 2, 0 W) must be
written. A running own charge or discharge (read back), or a run that armed and runs
(its record exists and its dispatch is active), is never overridden.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    NUMBER_DISCHARGE_CUTOFF_SOC,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    REASON_STEP_NOT_HOLD,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)

FLOOR = 23  # the rounded write floor of a 22 % plan floor
SOC = 21.0
TINY_KW = 0.064
OPENS = NOW + timedelta(minutes=30)


def _run(opens=OPENS):
    """An admitted run whose window opens at ``opens``."""
    return SimpleNamespace(
        intent=const.EXECUTION_INTENT_GRID_CHARGE,
        run_id="run-1",
        actionable_at=lambda now: now >= opens,
    )


def _lp(hass, *, kw=TINY_KW, executed=0.0, soc=SOC):
    coord = _coordinator(hass, _reserve(10, 22))
    coord.ems_live = SimpleNamespace(
        own_mode_active=False,
        source=SOURCE_LP,
        commanded_battery_kw=kw,
        executed_step_kw=executed,
    )
    coord._read_soc_percent = lambda: soc
    return coord


def _own_mode(hass):
    coord = _coordinator(hass, _reserve(10, 22))
    coord._read_soc_percent = lambda: SOC
    return coord


async def _arm_own_charge(hass, kw: float = -3.0) -> None:
    """A running own dispatch: the marker claimed and a charge (or discharge) armed."""
    for step in plan_marker_claim() + plan_dispatch_arm(
        mode=2, power_kw=kw, cutoff_soc_percent=FLOOR, duration_minutes=20
    ):
        data = {"entity_id": step.entity_id}
        if step.option is not None:
            data["option"] = step.option
        elif step.value is not None:
            data["value"] = step.value
        await hass.services.async_call(step.domain, step.service, data, blocking=True)


async def _enforce(coord, hass, now=NOW):
    return await coord._async_enforce_floor_hold(now, _snapshot(hass))


def _assert_hold(fake, coord) -> None:
    registers = fake.read_back()
    assert coord._floor_hold_percent() == FLOOR
    assert registers[DISPATCH_CUTOFF_SOC] == float(FLOOR)
    assert registers[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()
    assert registers[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"


# --- Fix 1: a step the quarter decision does not execute is a hold ----------


async def test_a_tiny_non_executable_step_below_the_floor_writes_the_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)
    assert coord._floor_hold == (FLOOR, NOW)


@pytest.mark.parametrize("kw", [3.0, -3.0])
async def test_a_running_own_step_is_not_overridden(hass: HomeAssistant, kw) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=kw, executed=abs(kw))
    # The own charge (or discharge) really runs: the read-back proves it.
    await _arm_own_charge(hass, -kw)
    writes = fake.total_writes
    assert await _enforce(coord, hass) == REASON_STEP_NOT_HOLD
    assert fake.total_writes == writes
    assert fake.read_back()[DISPATCH_POWER] == -kw


@pytest.mark.parametrize("executed", [None, 3.0])
async def test_a_planned_step_that_does_not_run_gets_the_hold(
    hass: HomeAssistant, executed
) -> None:
    """Path A: the decision charges, the start was refused, nothing runs."""
    fake = _fake(hass)
    coord = _lp(hass, kw=3.0, executed=executed)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


# --- Fix 2: a run waiting for its window does not keep the hold away --------


async def test_an_admitted_run_with_a_closed_window_gets_the_hold_lp(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=0.0)
    coord._carried = _run()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


async def test_an_admitted_run_with_a_closed_window_gets_the_hold_own_mode(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _own_mode(hass)
    coord._carried = _run()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


async def test_both_gaps_together_write_the_hold(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    coord._carried = _run()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


@pytest.mark.parametrize("make", [_lp, _own_mode])
async def test_a_run_with_its_window_open_but_no_record_gets_the_hold(
    hass: HomeAssistant, make
) -> None:
    fake = _fake(hass)
    coord = make(hass)
    coord._carried = _run(opens=NOW)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


async def test_a_running_run_record_is_busy_whatever_the_window(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    coord._carried = _run()
    await _arm_own_charge(hass)
    coord.store.execution_record = {"run_id": "run-1"}
    writes = fake.total_writes
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_BUSY
    assert fake.total_writes == writes
    assert coord.store.execution_record == {"run_id": "run-1"}


def test_a_run_owns_the_battery_only_with_a_record_and_a_running_dispatch(
    hass,
) -> None:
    coord = _lp(hass)
    coord._carried = _run()
    running = SimpleNamespace(dispatch_active=True)
    idle = SimpleNamespace(dispatch_active=False)
    assert coord._run_owns_battery(NOW, running) is False
    assert coord._run_owns_battery(OPENS, running) is False
    coord.store.execution_record = {"run_id": "run-1"}
    assert coord._run_owns_battery(NOW, running) is True
    assert coord._run_owns_battery(OPENS, running) is True
    # A leftover record with nothing running commands nothing.
    assert coord._run_owns_battery(NOW, idle) is False
    # Without a read-back the record is trusted: nothing is overwritten blind.
    assert coord._run_owns_battery(NOW, None) is True


async def test_the_hold_is_renewed_while_the_run_waits(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=0.0)
    coord._carried = _run()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    for minute in range(1, 30):
        now = NOW + timedelta(minutes=minute)
        await coord._async_renew_floor_hold(now, _snapshot(hass))
        assert coord._floor_hold is not None
        assert fake.inverter_mode() == "dispatch"
    assert coord.sends > 1
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(FLOOR)


async def test_the_run_start_replaces_the_hold_when_the_window_opens(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=0.0)
    coord._carried = _run()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    # The real ownership rule from here on.
    del coord._ownership_now
    coord._plan = None
    coord._release_receipt = None
    snap = _snapshot(hass)
    # The window opens: the run has not armed, so the hold stays in memory (and
    # is not written again) and the start meets our own hold, not a foreign
    # dispatch.
    sends = coord.sends
    assert await _enforce(coord, hass, OPENS) == const.FLOOR_ENFORCE_HELD
    assert coord.sends == sends
    await coord._async_renew_floor_hold(OPENS, snap)
    assert coord._floor_hold is not None
    assert coord._ownership_now(snap, OPENS) == const.OWNERSHIP_OWN_HOLD
    # The run's command lands over the hold, never below the inverter cutoff.
    steps = plan_dispatch_arm(
        mode=2, power_kw=-3.0, cutoff_soc_percent=FLOOR, duration_minutes=20
    )
    assert not coord._start_cutoff_below_inverter(
        SimpleNamespace(cutoff_soc_percent=FLOOR)
    )
    assert await coord._async_send_locked(steps, now=OPENS, verify=None)
    assert fake.read_back()[DISPATCH_POWER] == -3.0
    # The arm records the run; the renewal then releases the hold.
    coord.store.execution_record = {"run_id": "run-1"}
    await coord._async_renew_floor_hold(OPENS, _snapshot(hass))
    assert coord._floor_hold is None
    assert fake.read_back()[DISPATCH_POWER] == -3.0


# --- The physical tick reaches the enforcement for a waiting run -------------


def _tick_ready(coord, monkeypatch, fake) -> list[str]:
    ticks: list[str] = []
    coord._capture_quarter_progress = lambda: None
    coord._quarter_clamps = set()
    coord._refresh_executing_quarter = lambda now: None
    coord._accrue_quarter_progress = lambda now: None
    coord._record_dispatch_start_sample = lambda *a, **k: None
    coord._observe_arm = lambda *a, **k: None
    coord._flush_unrecorded_end = lambda: None
    coord._note_tick = lambda now, reason, **k: ticks.append(reason)
    coord._note_lifecycle = lambda *a, **k: None
    real = coord_mod.read_snapshot

    def snapshot(hass, options=None):
        # As ``_snapshot``: the fake has no dispatch-start sensor.
        return dataclasses.replace(
            real(hass, options=options),
            dispatch_active=fake.inverter_mode() == "dispatch",
            dispatch_duration_minutes=float(fake.registers[DISPATCH_DURATION]),
        )

    monkeypatch.setattr(coord_mod, "read_snapshot", snapshot)
    return ticks


async def test_the_tick_writes_the_hold_for_a_run_waiting_for_its_window(
    hass: HomeAssistant, monkeypatch
) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    coord._carried = _run()
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


async def test_the_tick_writes_the_hold_for_an_open_run_without_a_record(
    hass: HomeAssistant, monkeypatch
) -> None:
    fake = _fake(hass)
    coord = _lp(hass)
    coord._carried = _run(opens=NOW)
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


async def test_the_tick_holds_the_floor_beside_a_record_with_nothing_running(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Path B at the tick: a start left its record, but nothing armed."""
    fake = _fake(hass)
    coord = _lp(hass)
    coord._carried = _run(opens=NOW)
    coord.store.execution_record = {"run_id": "run-1"}
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert coord._floor_hold == (FLOOR, NOW)
    # The hold's claim replaces the leftover record.
    assert coord.store.execution_record is None
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


# --- The hold is re-asserted right after load (#2226) ------------------------

_RESERVE_STATES = ("off", "on-not-raised", "on-raised")


def _reserve_state(coord, state: str) -> None:
    """The emergency reserve off, on below the plan floor, or on above it."""
    on = state != "off"
    coord.entry = SimpleNamespace(
        data={}, options={const.CONF_EMERGENCY_RESERVE_ENABLED: on}
    )
    frac = {"off": None, "on-not-raised": 0.05, "on-raised": 0.30}[state]
    coord.emergency_reserve = (
        None
        if frac is None
        else SimpleNamespace(enabled=True, current_reserve_frac=frac)
    )


async def _early(coord, hass, monkeypatch, fake):
    """The tick the load schedules, run to completion."""
    ticks = _tick_ready(coord, monkeypatch, fake)
    coord._execution_lock = asyncio.Lock()
    coord._schedule_early_floor_hold()
    await hass.async_block_till_done()
    return ticks


@pytest.mark.parametrize("state", _RESERVE_STATES)
async def test_the_early_tick_writes_the_hold_when_the_dispatch_is_off(
    hass: HomeAssistant, monkeypatch, state
) -> None:
    fake = _fake(hass)
    coord = _own_mode(hass)
    _reserve_state(coord, state)
    # The restored in-memory hold with the dispatch off in read-back: the
    # restart case; before this, nothing wrote it until the first minute tick.
    coord._floor_hold = (FLOOR, NOW - timedelta(minutes=1))
    assert fake.inverter_mode() != "dispatch"
    before_cutoff = fake.inverter_cutoff
    await _early(coord, hass, monkeypatch, fake)
    registers = fake.read_back()
    expected = max(FLOOR, 31) if state == "on-raised" else FLOOR
    assert fake.inverter_mode() == "dispatch"
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] >= expected
    assert registers[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()
    # Volatile only: the inverter's own (persistent) cutoff is never written.
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0
    assert fake.inverter_cutoff == before_cutoff


@pytest.mark.parametrize("state", _RESERVE_STATES)
async def test_the_early_tick_writes_nothing_with_a_hold_in_readback(
    hass: HomeAssistant, monkeypatch, state
) -> None:
    fake = _fake(hass)
    coord = _own_mode(hass)
    _reserve_state(coord, state)
    await _arm_own_charge(hass, kw=0.0)
    held = {"on-raised": 31}.get(state, FLOOR)
    coord._floor_hold = (held, dt_util.now())
    coord.sends = 0
    await _early(coord, hass, monkeypatch, fake)
    assert coord.sends == 0


@pytest.mark.parametrize("case", ["off", "trial", "run-owns", "no-floor", "foreign"])
async def test_the_early_tick_keeps_every_gate(
    hass: HomeAssistant, monkeypatch, case
) -> None:
    fake = _fake(hass)
    coord = _own_mode(hass)
    if case == "off":
        coord.control_mode = const.CONTROL_MODE_OFF
    elif case == "trial":
        coord.config = SimpleNamespace(control_execution_enabled=False, dry_run=False)
    elif case == "run-owns":
        # A run that armed and runs: its record exists and its dispatch is active.
        coord.store.execution_record = {"run_id": "run-1"}

        # The run's own tick logic (here: the orphan stop of a record with no
        # quarter) is out of scope; it is recorded and never replaced by a hold.
        async def abandon(*args, **kwargs):
            return None

        coord._abandon_execution = abandon
        await _arm_own_charge(hass)
    elif case == "no-floor":
        coord.data = {}
        coord.entry = SimpleNamespace(data={}, options={})
        coord.emergency_reserve = None
    else:
        coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_FOREIGN
        await _arm_own_charge(hass)
    before = dict(fake.read_back())
    await _early(coord, hass, monkeypatch, fake)
    # No floor hold is written: no claim, and the cutoff register is untouched.
    assert coord._floor_hold is None
    if case != "run-owns":
        # (A run's own tick logic may still act on its dispatch; it is never
        # replaced by a hold, which is the claim asserted above.)
        assert fake.read_back()[DISPATCH_CUTOFF_SOC] == before[DISPATCH_CUTOFF_SOC]


async def test_without_the_early_tick_a_restored_hold_stays_unwritten(
    hass: HomeAssistant,
) -> None:
    """The gap itself: the restored hold is in memory, the dispatch is off.

    The enforcement attempt returns ``FLOOR_ENFORCE_HELD`` on the in-memory hold
    (``_floor_enforcement_attempt``), so only the renewal inside the physical
    tick writes it, and that tick first fires ``SAFETY_SAMPLE_SECONDS`` after
    load. Until then nothing is written.
    """
    fake = _fake(hass)
    coord = _own_mode(hass)
    coord._floor_hold = (FLOOR, NOW - timedelta(minutes=1))
    assert fake.inverter_mode() != "dispatch"
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_HELD
    )
    assert fake.inverter_mode() != "dispatch"
    assert fake.total_writes == 0


async def test_async_start_schedules_the_early_tick(
    hass: HomeAssistant, setup_integration, monkeypatch
) -> None:
    """The real ``async_start`` runs one physical tick at once (the call site)."""
    coordinator = setup_integration.runtime_data
    ticks: list[object] = []

    async def spy(now):
        ticks.append(now)

    monkeypatch.setattr(coordinator, "_async_physical_tick", spy)
    coordinator.async_start()
    await hass.async_block_till_done()
    assert len(ticks) == 1
