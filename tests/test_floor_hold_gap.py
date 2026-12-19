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

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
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


# --- Fix 2: a run waiting for its window does not keep the hold away --------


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
