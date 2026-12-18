"""Regression: SoC just above the floor, flat prices, a constant house load.

Synthetic values only. A live run on an earlier beta showed a charge/discharge
yo-yo around the floor: the SoC drained to the inverter cutoff, repeated
recovery campaigns bought energy at a flat price and part of it was discharged
again below the floor. This file measures what the current code does:

* Layer 1 (planner): the LP never discharges below the floor, and the recovery
  purchase stays inside the shortfall budget and the bounded recovery window.
* Layer 2 (hold): the own-mode floor hold keeps mode 2, power 0 and the rounded
  floor as cutoff, and the SoC never ends under the floor through discharge.
* Layer 3 (rolling replan): replanning every quarter from the SoC the plan
  itself produced buys the recovery as one campaign, never repeated ones.

Every layer runs in the three emergency-reserve states (off, on and not raised,
on and raised); when raised, the higher reserve floor wins over the minimum SoC.
"""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    device_cutoff_percent,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    RECOVERY_WINDOW_STEPS_NORMAL,
    recovery_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs

from .fakes import FakeAlphaEss
from .test_lp_recovery_charge import (
    CAP,
    MIN_SOC,
    STATES,
    _inputs,
    _prepare_state_quiet,
    _problem,
)

TOL = 1e-6
QN = 48  # planning horizon in quarters
LOAD_KW = 1.0
STEP_H = 0.25
PRICE = 0.30
RAISED = 0.4  # the reserve target of the raised state (see _NORMAL there)
# Effective floor in kWh per state: the higher of the minimum SoC and the reserve.
FLOOR_KWH = {
    "off": MIN_SOC * CAP,
    "on_not_raised": MIN_SOC * CAP,
    "on_raised": RAISED * CAP,
}
# Start just above the minimum SoC, and just below it (the recovery case).
ABOVE = MIN_SOC * CAP + 0.1
BELOW = MIN_SOC * CAP - 0.1


def _planner_inputs(soc0: float) -> PlannerInputs:
    base = _problem(emergency_floor_frac=None, block_arbitrage=False)
    battery = replace(base.battery, min_soc_frac=MIN_SOC)
    problem = replace(
        base,
        battery=battery,
        steps=QN,
        step_h=STEP_H,
        import_price=[PRICE] * QN,
        export_price=[0.0] * QN,
        load_kwh=[LOAD_KW * STEP_H] * QN,
        pv_kwh=[0.0] * QN,
        soc0_kwh=soc0,
        recovery_mode="normal",
    )
    return replace(_inputs(problem), fallback_problem=replace(problem, steps=QN - 2))


def _plan(state: str, soc0: float):
    out = _prepare_state_quiet(state, _planner_inputs(soc0))
    sol = build_and_solve(out.problem)
    assert sol.status == "Optimal"
    return out.problem, sol


def _campaign(sol, soc0: float, floor_kwh: float) -> list[int]:
    """Quarters in which energy is bought before the SoC first reaches the floor."""
    soc = np.asarray(sol.soc_kwh)
    reached = np.nonzero(soc >= floor_kwh - TOL)[0]
    t_reach = int(reached[0]) if soc0 < floor_kwh - TOL and len(reached) else -1
    charge = np.asarray(sol.charge_ac_kwh)
    return [t for t in range(t_reach + 1) if charge[t] > TOL]


# --- Layer 1: planner ---------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("soc0", [ABOVE, BELOW], ids=["above-floor", "below-floor"])
def test_planner_never_ends_a_quarter_below_the_floor(state, soc0) -> None:
    _, sol = _plan(state, soc0)
    floor = FLOOR_KWH[state]
    soc = np.asarray(sol.soc_kwh)
    if soc0 >= floor:
        # Starting above the floor: the plan never discharges under it.
        assert soc.min() >= floor - TOL
    else:
        # Starting below the floor: no discharge until the floor is reached.
        reached = int(np.argmax(soc >= floor - TOL))
        discharge = np.asarray(sol.discharge_ac_kwh)
        assert float(discharge[: reached + 1].sum()) <= TOL
        assert soc[reached:].min() >= floor - TOL


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("soc0", [ABOVE, BELOW], ids=["above-floor", "below-floor"])
def test_recovery_purchase_is_inside_the_budget_and_the_window(state, soc0) -> None:
    problem, sol = _plan(state, soc0)
    floor = FLOOR_KWH[state]
    budget = recovery_shortfall_kwh(problem)
    assert problem.recovery_grid_charge_kwh == pytest.approx(budget)
    assert budget == pytest.approx(max(0.0, floor - soc0))
    campaign = _campaign(sol, soc0, floor)
    if budget == 0.0:
        # Nothing to recover: no recovery campaign at all.
        assert campaign == []
        return
    charge = np.asarray(sol.charge_ac_kwh)
    # The energy stored by the campaign is exactly the shortfall (lossless
    # synthetic battery), so no more than the budget is bought for recovery.
    assert float(charge[campaign].sum()) == pytest.approx(budget, abs=1e-4)
    # Measured for flat prices: the window does not extend beyond the bounded
    # one. Which quarter of the tied flat-price window the solver picks first
    # varies per state, so only the bounds are asserted.
    assert campaign[-1] <= RECOVERY_WINDOW_STEPS_NORMAL - 1


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("soc0", [ABOVE, BELOW], ids=["above-floor", "below-floor"])
def test_recovery_is_one_contiguous_block_in_the_plan(state, soc0) -> None:
    _, sol = _plan(state, soc0)
    campaign = _campaign(sol, soc0, FLOOR_KWH[state])
    if campaign:
        assert campaign == list(range(campaign[0], campaign[-1] + 1))


def test_raised_floor_wins_over_the_minimum_soc() -> None:
    # Same start, same prices: the raised reserve plans the larger shortfall.
    base, _ = _plan("on_not_raised", ABOVE)
    raised, sol = _plan("on_raised", ABOVE)
    assert base.recovery_grid_charge_kwh == 0.0
    assert raised.recovery_grid_charge_kwh == pytest.approx(RAISED * CAP - ABOVE)
    assert min(raised.recovery_floor_frac) == pytest.approx(RAISED)
    assert np.asarray(sol.soc_kwh)[-1] >= RAISED * CAP - TOL


def test_winter_window_lifts_the_not_raised_reserve_to_the_winter_target() -> None:
    # The planning date (2027-01-05) is inside the default winter window, so the
    # same "on, not raised" reserve (normal target = minimum SoC) now plans the
    # winter target of 0.40 as its floor: the winter floor wins over the minimum.
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_EMERGENCY_TARGET_WINTER,
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt

    options = {
        rt.CONF_EMERGENCY_RESERVE_ENABLED: True,
        rt.CONF_EMERGENCY_TARGET_NORMAL: MIN_SOC,
    }
    out = _prepare_state_quiet("on_not_raised", _planner_inputs(ABOVE), options)
    problem = out.problem
    assert DEFAULT_EMERGENCY_TARGET_WINTER > MIN_SOC
    assert min(problem.recovery_floor_frac) == pytest.approx(
        DEFAULT_EMERGENCY_TARGET_WINTER
    )
    assert problem.recovery_grid_charge_kwh == pytest.approx(
        DEFAULT_EMERGENCY_TARGET_WINTER * CAP - ABOVE
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    assert np.asarray(sol.soc_kwh)[-1] >= DEFAULT_EMERGENCY_TARGET_WINTER * CAP - TOL


# --- Layer 2: the own-mode floor hold on the fake inverter ----------------------

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
QUARTERS = 16
#: The physical tick: beta.77.1 renews the hold every 60 s against a 180 s
#: dead-man, so the harness ticks every minute (a 5-minute tick would let it lapse).
TICK_MINUTES = 1


def _reserve(configured: float, floor: float | None) -> BatteryReserve:
    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=configured,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=floor,
    )


# (reserve, cutoff register the hold writes, start SoC percent just above it)
_HOLD_STATES = [
    pytest.param(_reserve(15, None), 16, 17.0, id="off"),
    pytest.param(_reserve(15, None), 16, 17.0, id="on_not_raised"),
    pytest.param(_reserve(15, 40), 41, 42.0, id="on_raised"),
]


def _coordinator(hass: HomeAssistant, fake: FakeAlphaEss, reserve):
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = hass
    coord._schedule_options = None
    coord.control_mode = const.CONTROL_MODE_ACTIVE
    coord.config = SimpleNamespace(control_execution_enabled=True, dry_run=False)
    coord.ems_live = SimpleNamespace(own_mode_active=True)
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=None, schedule_save=lambda: None
    )
    coord._carried = None
    coord._quarter = None
    coord._floor_hold = None
    coord._floor_enforcement = None
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_OWNED

    async def send(steps, *, now, verify):
        for step in steps:
            data = {"entity_id": step.entity_id}
            if step.option is not None:
                data["option"] = step.option
            elif step.value is not None:
                data["value"] = step.value
            await hass.services.async_call(
                step.domain, step.service, data, blocking=True
            )
        return verify is None or coord._staged_write_landed(verify)

    coord._async_send_locked = send
    return coord


def _snapshot(hass: HomeAssistant, fake: FakeAlphaEss):
    real = coord_mod.read_snapshot(hass, options=None)
    return dataclasses.replace(
        real,
        dispatch_active=fake.inverter_mode() == "dispatch",
        dispatch_duration_minutes=float(fake.registers[DISPATCH_DURATION]),
    )


def _house_fake(hass: HomeAssistant, soc: float) -> FakeAlphaEss:
    fake = FakeAlphaEss(hass)
    fake.house_load_kw = LOAD_KW
    fake.battery_capacity_kwh = CAP
    fake.cutoff_enforced = True
    fake.soc = soc
    return fake


@pytest.mark.parametrize(("reserve", "floor", "start"), _HOLD_STATES)
async def test_hold_keeps_the_soc_at_the_floor_over_sixteen_quarters(
    hass: HomeAssistant, reserve, floor, start
) -> None:
    assert floor == device_cutoff_percent(reserve.write_floor_percent)
    fake = _house_fake(hass, start)
    coord = _coordinator(hass, fake, reserve)
    coord._read_soc_percent = lambda: fake.soc  # the fake's own SoC, in percent
    quarters = []
    for q in range(QUARTERS):
        for tick in range(15 // TICK_MINUTES):
            now = NOW + timedelta(minutes=15 * q + TICK_MINUTES * tick)
            snapshot = _snapshot(hass, fake)
            await coord._async_renew_floor_hold(now, snapshot)
            if coord._floor_hold is None:
                await coord._async_enforce_floor_hold(now, snapshot)
            fake.advance(TICK_MINUTES)
        quarters.append((fake.soc, fake.inverter_mode(), fake.read_back()))
    for soc, mode, registers in quarters:
        # The hold registers stand in every quarter while no run is active.
        assert mode == "dispatch"
        assert registers[DISPATCH_POWER] == 0.0
        assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
        # No discharge at or below the floor: the SoC stays where it started.
        assert soc >= floor - 1e-9
    assert quarters[-1][0] == pytest.approx(start)


@pytest.mark.parametrize(("reserve", "floor", "start"), _HOLD_STATES)
async def test_without_the_hold_the_same_scenario_drains_below_the_floor(
    hass: HomeAssistant, reserve, floor, start
) -> None:
    """Negative control: the hold test above is not vacuous."""
    fake = _house_fake(hass, start)
    for _ in range(QUARTERS):
        fake.advance(15)
    assert fake.soc < floor


# --- Layer 3: rolling replan, one campaign -------------------------------------


def _roll(state: str, soc0: float, quarters: int = QUARTERS):
    """Replan every quarter from the SoC the previous plan produced."""
    soc = soc0
    history = []
    for _ in range(quarters):
        problem, sol = _plan(state, soc)
        nxt = float(sol.soc_kwh[0])
        history.append(
            {
                "soc_before": soc,
                "soc_after": nxt,
                "charge": float(sol.charge_ac_kwh[0]),
                "budget": problem.recovery_grid_charge_kwh,
            }
        )
        soc = nxt
    return history


def _campaigns(history, floor: float) -> list[list[int]]:
    """Runs of consecutive quarters that buy energy while below the floor."""
    runs: list[list[int]] = []
    for q, h in enumerate(history):
        if h["soc_before"] < floor - TOL and h["charge"] > TOL:
            if runs and runs[-1][-1] == q - 1:
                runs[-1].append(q)
            else:
                runs.append([q])
    return runs


# Finding (rolling replan, raised reserve, flat prices): the first quarter of
# every new plan buys nothing, because the tied window lets the solver buy in
# quarters 1-2 and the window slides on with each replan. The recovery is
# deferred for as long as the plan is rerun every quarter.
_DEFERRED = {
    "above-floor": (
        "recovery never starts: over 16 quarters the SoC stays at 1.6 kWh "
        "(floor 4.0 kWh), charge 0.0 every quarter, budget 2.4 kWh"
    ),
    "below-floor": (
        "recovery stalls: the SoC stops at 2.75 kWh (floor 4.0 kWh) after the "
        "first two quarters and charge is 0.0 for the other 14, budget 1.25 kWh"
    ),
}


def _rolling_params():
    for state in STATES:
        for soc0, name in ((ABOVE, "above-floor"), (BELOW, "below-floor")):
            marks = []
            if state == "on_raised":
                marks.append(pytest.mark.xfail(strict=True, reason=_DEFERRED[name]))
            yield pytest.param(state, soc0, marks=marks, id=f"{name}-{state}")


@pytest.mark.parametrize(("state", "soc0"), _rolling_params())
def test_rolling_recovery_is_one_campaign_and_never_dips_again(state, soc0) -> None:
    floor = FLOOR_KWH[state]
    history = _roll(state, soc0)
    runs = _campaigns(history, floor)
    assert len(runs) <= 1
    if soc0 < floor:
        assert len(runs) == 1
        run = runs[0]
        assert run[0] == 0
        assert run[-1] <= RECOVERY_WINDOW_STEPS_NORMAL - 1
        bought = sum(history[q]["charge"] for q in run)
        stored = history[run[-1]]["soc_after"] - soc0
        # Within the shortfall budget: everything stored is the shortfall, and
        # the rest of the purchase only serves the house load of those quarters.
        assert stored <= (floor - soc0) + TOL
        assert bought <= (floor - soc0) + LOAD_KW * STEP_H * len(run) + TOL
        reached = run[-1]
    else:
        assert runs == []
        reached = 0
    # After the campaign (or from the start) the SoC never falls under the floor
    # again: nothing bought is discharged below it.
    assert all(h["soc_after"] >= floor - TOL for h in history[reached:])
    assert all(h["soc_before"] >= floor - TOL for h in history[reached + 1 :])
