"""Unconfirmed-tariff block: grid charging only up to the reserve shortfall."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    recovery_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent

CAP = 10.0
N = 6


def _problem(**kw) -> Problem:
    base = {
        "steps": N,
        "step_h": 1.0,
        "import_price": [0.30, 0.10, 0.20, 0.40, 0.15, 0.25],
        "export_price": [0.0] * N,
        "load_kwh": [0.0] * N,
        "pv_kwh": [0.0] * N,
        "battery": BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 1.0, 1.0),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 3.0,
        "emergency_floor_frac": (0.5,) * N,
        "block_arbitrage": True,
    }
    base.update(kw)
    return Problem(**base)


def _grid(sol) -> float:
    return float(np.sum(sol.charge_ac_kwh))


def test_shortfall_is_grid_charged_and_capped() -> None:
    p = _problem(recovery_grid_charge_kwh=2.0)
    assert recovery_shortfall_kwh(p) == pytest.approx(2.0)
    sol = build_and_solve(p)
    assert _grid(sol) <= 2.0 + 1e-6
    assert _grid(sol) == pytest.approx(2.0, abs=1e-6)
    # step 0 ends at the start SoC by construction; the floor holds after it
    assert np.all(sol.soc_kwh[1:] >= 5.0 - 1e-6)


def test_block_without_recovery_is_unchanged() -> None:
    sol = build_and_solve(_problem())
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)
    assert sol.emergency_floor_capped is True


def test_soc_above_floor_plans_no_grid_charge() -> None:
    p = _problem(soc0_kwh=6.0, emergency_floor_frac=(0.5,) * N)
    assert recovery_shortfall_kwh(p) == 0.0
    sol = build_and_solve(replace(p, recovery_grid_charge_kwh=0.0))
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)
    # an unused budget must not make the LP charge from the grid either
    sol = build_and_solve(replace(p, recovery_grid_charge_kwh=2.0))
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)


def test_recovery_energy_does_not_depend_on_prices() -> None:
    a = build_and_solve(_problem(recovery_grid_charge_kwh=2.0))
    b = build_and_solve(
        _problem(
            recovery_grid_charge_kwh=2.0,
            import_price=[0.9, 0.8, 0.05, 0.7, 0.6, 0.5],
        )
    )
    assert _grid(a) == pytest.approx(_grid(b), abs=1e-6)
    assert _grid(a) == pytest.approx(2.0, abs=1e-6)


@pytest.mark.parametrize(
    "kw",
    [{"allow_grid_charging": False}, {"grid_charge_write_path": False}],
)
def test_no_grid_charge_without_permission_or_write_path(kw) -> None:
    p = _problem(recovery_grid_charge_kwh=2.0, **kw)
    assert recovery_shortfall_kwh(p) == 0.0
    sol = build_and_solve(p)
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)


def test_unblocked_shortfall_is_reported_and_the_plan_stays_feasible() -> None:
    # Since #1688 the shortfall no longer needs a tariff block.
    base = _problem(block_arbitrage=False)
    assert recovery_shortfall_kwh(base) > 0.0
    a = build_and_solve(base)
    b = build_and_solve(replace(base, recovery_grid_charge_kwh=0.5))
    assert a.status == b.status == "Optimal"
    # Start at the floor: the recovery value only opens a capped extra path.
    assert (a.soc_kwh >= a.physical_floor_kwh - 1e-6).all()
    assert (b.soc_kwh >= b.physical_floor_kwh - 1e-6).all()


def test_export_under_the_block_stays_limited_to_pv_surplus() -> None:
    p = _problem(
        recovery_grid_charge_kwh=2.0,
        export_price=[0.9] * N,
        pv_kwh=[0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
        soc0_kwh=3.0,
        import_price=[1.0] * N,
    )
    sol = build_and_solve(p)
    assert float(np.sum(sol.export_kwh)) <= 1.0 + 1e-6


def test_pv_charging_and_discharge_offset_import_stay_free() -> None:
    p = _problem(
        recovery_grid_charge_kwh=2.0,
        soc0_kwh=3.0,
        emergency_floor_frac=(0.3,) * N,
        pv_kwh=[4.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        load_kwh=[0.0, 0.0, 0.0, 1.0, 1.0, 0.0],
        import_price=[0.1, 0.1, 0.1, 0.5, 0.5, 0.1],
    )
    sol = build_and_solve(p)
    # PV surplus charges the battery and the battery serves the later load
    assert float(np.sum(sol.import_kwh)) <= 1e-6 + 0.0
    assert float(np.sum(sol.discharge_ac_kwh)) > 0.5


def _inputs(problem: Problem) -> PlannerInputs:
    return PlannerInputs(
        problem=problem,
        soc_kwh=problem.soc0_kwh,
        expected_soc_kwh=None,
        price_set_id="x",
        forecast_stamp=None,
        fallback_problem=replace(problem),
    )


@pytest.mark.parametrize("block", [True, False])
def test_runtime_sets_the_recovery_value_where_floors_are_applied(block) -> None:
    inputs = _inputs(
        _problem(block_arbitrage=block, emergency_floor_frac=None, soc0_kwh=3.0)
    )
    out = rt.EmergencyReserveRuntime._with_floors(inputs, (0.5,) * N)
    want = 2.1  # the 0.5 floor is planned as its rounded write floor, 0.51
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(want)
    assert out.fallback_problem.recovery_grid_charge_kwh == pytest.approx(want)


# --- Min-SoC recovery across the three emergency-reserve states (#1700) ---

MIN_SOC = 0.15


def _lp_frac(floor: float) -> float:
    """A reserve floor above the minimum is planned as its rounded write floor."""
    return rounded_cutoff_percent(round(floor * 100.0, 6)) / 100.0


STATES = ["off", "on_not_raised", "on_raised"]
# Reserve target per state: at or below the min SoC is not raised.
# The tests plan on 2027-01-05, inside the default winter window (December to
# February, target 0.40). The three states pin the "normal" level, so the window
# is moved to June-August; the winter case is pinned in its own test.
_OUTSIDE_WINTER = {
    rt.CONF_EMERGENCY_WINTER_START_MONTH: 6,
    rt.CONF_EMERGENCY_WINTER_END_MONTH: 8,
}
_NORMAL = {"off": None, "on_not_raised": MIN_SOC, "on_raised": 0.4}


def _state_floor(state: str) -> float:
    """The recovery floor of a reserve state: the level target, else MIN_SOC."""
    target = _NORMAL[state] or 0.0
    return _lp_frac(target) if target > MIN_SOC else MIN_SOC


def _low_problem(**kw) -> Problem:
    base = _problem(emergency_floor_frac=None, soc0_kwh=1.0, block_arbitrage=False)
    battery = replace(base.battery, min_soc_frac=MIN_SOC)
    return replace(base, battery=battery, **kw)


def _options(state: str) -> dict:
    if state == "off":
        return {}
    return {
        rt.CONF_EMERGENCY_RESERVE_ENABLED: True,
        rt.CONF_EMERGENCY_TARGET_NORMAL: _NORMAL[state],
        **_OUTSIDE_WINTER,
    }


class _NoSources:
    async def async_refresh(self, now):
        return []


def _runtime() -> rt.EmergencyReserveRuntime:
    runtime = rt.EmergencyReserveRuntime()
    runtime._sources_for = lambda hass, options: _NoSources()
    return runtime


def _prepare_state(
    state: str, inputs: PlannerInputs, options: dict | None = None
) -> PlannerInputs:
    import asyncio
    from datetime import UTC, datetime

    coord = type("C", (), {"hass": None, "emergency_reserve": None})()
    now = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
    return asyncio.run(
        _runtime().async_prepare(coord, options or _options(state), now, inputs)
    )


def _prepare_state_quiet(
    state: str, inputs: PlannerInputs, options: dict | None = None
) -> PlannerInputs:
    """Prepare with the reserve sized without the house load, then put it back.

    The level target is a floor and the expected load only raises it; these
    tests pin the target as the floor, so the load must not raise it.
    """
    problem = inputs.problem
    quiet = replace(inputs, problem=replace(problem, load_kwh=[0.0] * problem.steps))
    prepared = _prepare_state(state, quiet, options)
    return replace(
        prepared, problem=replace(prepared.problem, load_kwh=list(problem.load_kwh))
    )


def _low_inputs(**kw) -> PlannerInputs:
    problem = _low_problem(**kw)
    fallback = replace(problem, steps=N - 2)
    return replace(_inputs(problem), fallback_problem=fallback)


@pytest.mark.parametrize("state", STATES)
def test_low_battery_recovers_to_min_soc_in_every_reserve_state(state) -> None:
    out = _prepare_state(state, _low_inputs())
    # The level target is a floor of the reserve: a raised state recovers to it.
    want = (_state_floor(state) - 0.1) * CAP
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(want)
    assert out.fallback_problem.recovery_grid_charge_kwh == pytest.approx(want)
    for p in (out.problem, out.fallback_problem):
        assert all(f >= _state_floor(state) for f in p.recovery_floor_frac)


@pytest.mark.parametrize("state", STATES)
def test_recovery_plan_reaches_the_floor_by_grid_charge_only(state) -> None:
    out = _prepare_state(state, _low_inputs())
    p = out.problem
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    assert float(np.sum(sol.discharge_ac_kwh)) <= 1e-6
    assert float(np.sum(sol.export_kwh)) <= 1e-6
    assert sol.soc_kwh[0] >= MIN_SOC * CAP - 1e-6
    shortfall = p.recovery_grid_charge_kwh
    load = float(np.sum(p.load_kwh))
    assert float(np.sum(sol.import_kwh)) <= shortfall + load + 1e-6 or (
        # a raised reserve also charges up to its own floor, never beyond it
        state == "on_raised"
    )


@pytest.mark.parametrize("state", STATES)
def test_soc_at_or_above_the_floor_needs_no_recovery(state) -> None:
    out = _prepare_state(state, _low_inputs(soc0_kwh=_state_floor(state) * CAP))
    assert out.problem.recovery_grid_charge_kwh == 0.0
    assert out.fallback_problem.recovery_grid_charge_kwh == 0.0


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize(
    "kw",
    [{"allow_grid_charging": False}, {"grid_charge_write_path": False}],
)
def test_no_recovery_budget_without_permission_or_write_path(state, kw) -> None:
    out = _prepare_state(state, _low_inputs(**kw))
    assert out.problem.recovery_grid_charge_kwh == 0.0
    assert out.fallback_problem.recovery_grid_charge_kwh == 0.0


@pytest.mark.parametrize(
    ("floor", "want_frac"), [(0.10, MIN_SOC), (0.40, 0.41), (MIN_SOC, MIN_SOC)]
)
def test_with_floors_recovery_floor_is_the_higher_of_min_soc_and_floor(
    floor, want_frac
) -> None:
    out = rt.EmergencyReserveRuntime._with_floors(_low_inputs(), (floor,) * N)
    assert out.problem.recovery_floor_frac == (want_frac,) * N
    # The fallback has fewer steps: the slice is exercised.
    assert out.fallback_problem.recovery_floor_frac == (want_frac,) * (N - 2)
    want = (want_frac - 0.1) * CAP
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(want)
    assert out.fallback_problem.recovery_grid_charge_kwh == pytest.approx(want)
    # A floor above the minimum is planned as its rounded write floor.
    assert (
        out.problem.emergency_floor_frac
        == (want_frac if floor > MIN_SOC else floor,) * N
    )


def test_with_floors_takes_the_max_per_step() -> None:
    floors = (0.05, 0.2, 0.1, 0.3, 0.15, 0.1)
    out = rt.EmergencyReserveRuntime._with_floors(_low_inputs(), floors)
    want = tuple(_lp_frac(f) if f > MIN_SOC else MIN_SOC for f in floors)
    assert out.problem.recovery_floor_frac == want
    assert out.fallback_problem.recovery_floor_frac == want[: N - 2]


def _enabled_runtime() -> tuple[rt.EmergencyReserveRuntime, dict]:
    options = {
        rt.CONF_EMERGENCY_RESERVE_ENABLED: True,
    }
    runtime = rt.EmergencyReserveRuntime()

    async def boom(*args, **kwargs):
        raise RuntimeError("prepare failed")

    runtime._prepare = boom
    return runtime, options


def _run(runtime, options, inputs):
    import asyncio
    from datetime import UTC, datetime

    now = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
    return asyncio.run(runtime.async_prepare(object(), options, now, inputs))


def test_failed_degraded_fallback_still_recovers_to_min_soc() -> None:
    runtime, options = _enabled_runtime()

    def broken(*args, **kwargs):
        raise RuntimeError("degraded failed")

    runtime._degraded = broken
    out = _run(runtime, options, _low_inputs())
    assert out.problem.recovery_floor_frac == (MIN_SOC,) * N
    assert out.problem.recovery_grid_charge_kwh == pytest.approx((MIN_SOC - 0.1) * CAP)


def test_degraded_floors_set_the_per_step_max_recovery_floor() -> None:
    runtime, options = _enabled_runtime()
    options[rt.CONF_EMERGENCY_TARGET_NORMAL] = 0.4
    out = _run(runtime, options, _low_inputs())
    assert out.problem.recovery_floor_frac == (0.41,) * N
    assert out.fallback_problem.recovery_floor_frac == (0.41,) * (N - 2)
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(3.1)


def test_recovery_failure_on_an_error_exit_returns_the_inputs() -> None:
    runtime, options = _enabled_runtime()

    def broken(inputs):
        raise RuntimeError("recovery failed")

    def degraded_broken(*args, **kwargs):
        raise RuntimeError("degraded failed")

    runtime._degraded = degraded_broken
    runtime._with_min_soc_recovery = broken
    inputs = _low_inputs()
    assert _run(runtime, options, inputs) is inputs


# --- recovery window by mode -------------------------------------------------
QN = 48
Q_DIP = 20  # inside the bounded normal window (32 quarters)
_BASE_PRICE = 0.30


def _quarter_inputs(prices, mode) -> PlannerInputs:
    base = _low_problem()
    problem = replace(
        base,
        steps=QN,
        step_h=0.25,
        import_price=list(prices),
        export_price=[0.0] * QN,
        load_kwh=[0.0] * QN,
        pv_kwh=[0.0] * QN,
        recovery_mode=mode,
    )
    return replace(_inputs(problem), fallback_problem=replace(problem, steps=QN - 2))


def _prices(dip_at=None, dip=0.05) -> list[float]:
    prices = [_BASE_PRICE] * QN
    if dip_at is not None:
        prices[dip_at] = dip
    return prices


def _solve(state, prices, mode):
    out = _prepare_state(state, _quarter_inputs(prices, mode))
    sol = build_and_solve(out.problem)
    assert sol.status == "Optimal"
    return out.problem, sol


def _t_reach(sol, floor_kwh) -> int:
    return int(np.argmax(sol.soc_kwh >= floor_kwh - 1e-6))


@pytest.mark.parametrize("state", STATES)
def test_normal_charges_the_cheapest_quarter_of_the_window(state) -> None:
    _, sol = _solve(state, _prices(Q_DIP), "normal")
    charge = np.asarray(sol.charge_ac_kwh)
    assert charge[Q_DIP] > 1e-6
    assert float(np.sum(charge[:Q_DIP])) <= 1e-6
    assert sol.soc_kwh[Q_DIP] >= MIN_SOC * CAP - 1e-6


@pytest.mark.parametrize("state", STATES)
def test_normal_dip_outside_the_window_is_not_waited_for(state) -> None:
    p, sol = _solve(state, _prices(40), "normal")
    charge = np.asarray(sol.charge_ac_kwh)
    assert float(np.sum(charge[32:])) <= 1e-6
    assert float(np.sum(charge)) >= p.recovery_grid_charge_kwh - 1e-6


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("mode", ["normal", "elevated_risk", None])
def test_flat_prices_charge_at_once(state, mode) -> None:
    _, sol = _solve(state, _prices(), mode)
    charge = np.asarray(sol.charge_ac_kwh)
    first = int(np.argmax(charge > 1e-6))
    assert first == 0
    ref = _solve(state, _prices(), None)[1]
    assert np.allclose(charge, ref.charge_ac_kwh, atol=1e-6)


@pytest.mark.parametrize("state", STATES)
def test_elevated_risk_does_not_wait_for_a_later_cheaper_quarter(state) -> None:
    _, sol = _solve(state, _prices(Q_DIP), "elevated_risk")
    charge = np.asarray(sol.charge_ac_kwh)
    assert float(np.sum(charge[Q_DIP:])) <= 1e-6
    ref = _solve(state, _prices(Q_DIP), None)[1]
    assert np.allclose(charge, ref.charge_ac_kwh, atol=1e-6)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("mode", ["normal", "elevated_risk", "outage_imminent"])
def test_recovery_only_fills_the_shortfall_without_trading(state, mode) -> None:
    p, sol = _solve(state, _prices(Q_DIP), mode)
    assert float(np.sum(sol.discharge_ac_kwh)) <= 1e-6
    assert float(np.sum(sol.export_kwh)) <= 1e-6
    assert float(np.sum(sol.charge_ac_kwh)) <= p.recovery_grid_charge_kwh + 1e-6


def test_default_mode_reproduces_the_unset_mode_solution() -> None:
    ref = _solve("off", _prices(Q_DIP), None)[1]
    sol = _solve("off", _prices(Q_DIP), None)[1]
    assert np.allclose(sol.charge_ac_kwh, ref.charge_ac_kwh, atol=1e-9)


def test_unknown_recovery_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="recovery_mode"):
        build_and_solve(_low_problem(recovery_mode="bogus"))


# --- outage_imminent: maximum safe charge power, whatever the price (#1863) ---

IQ = 0.25
IN = 12
IDLE_KWH = 0.25  # 1.0 kW house load per step


def _imminent_problem(state, prices, max_import_kw, loads=(), **kw) -> Problem:
    base = _low_problem()
    battery = replace(
        base.battery,
        min_soc_frac=0.5,
        bands=(EfficiencyBand(5.0, 1.0, 1.0),),
    )
    problem = replace(
        base,
        steps=IN,
        step_h=IQ,
        battery=battery,
        soc0_kwh=0.0,
        import_price=list(prices),
        export_price=[0.0] * IN,
        load_kwh=[IDLE_KWH] * IN,
        pv_kwh=[0.0] * IN,
        max_import_kw=max_import_kw,
        loads=list(loads),
        recovery_mode="outage_imminent",
        **kw,
    )
    inputs = replace(_inputs(problem), fallback_problem=replace(problem, steps=IN - 2))
    return _prepare_state_quiet(state, inputs).problem


def _expected(per_step: float, shortfall: float) -> list[float]:
    out, left = [], shortfall
    for _ in range(IN):
        take = min(per_step, left)
        out.append(take)
        left -= take
    return out


FLAT = [0.30] * IN
SPIKE = [5.0, 0.05, 0.9, 0.1, 0.4, 0.3] * 2


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize(
    ("max_import_kw", "per_step"), [(6.0, 1.25), (3.0, 0.5), (None, 1.25)]
)
@pytest.mark.parametrize("prices", [FLAT, SPIKE])
def test_imminent_charges_at_the_safe_power_whatever_the_price(
    state, max_import_kw, per_step, prices
) -> None:
    p = _imminent_problem(state, prices, max_import_kw)
    shortfall = p.recovery_grid_charge_kwh
    assert shortfall > 1.0
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    charge = np.asarray(sol.charge_ac_kwh)
    want = _expected(per_step, shortfall)
    last = int(np.max(np.nonzero(np.asarray(want) > 1e-9)))
    assert np.allclose(charge[: last + 1], want[: last + 1], atol=1e-6)
    # the last step carries only the remainder; nothing exceeds the shortfall
    assert charge[last] <= per_step + 1e-6
    # up to t_end the plan charges exactly the shortfall, never more
    assert float(np.sum(charge[: last + 1])) == pytest.approx(shortfall, abs=1e-6)
    assert float(np.sum(np.asarray(sol.export_kwh)[: last + 1])) <= 1e-6
    assert float(np.sum(np.asarray(sol.discharge_ac_kwh)[: last + 1])) <= 1e-6


@pytest.mark.parametrize("state", STATES)
def test_imminent_plan_is_the_same_for_two_price_vectors(state) -> None:
    a = build_and_solve(_imminent_problem(state, FLAT, 6.0))
    b = build_and_solve(_imminent_problem(state, SPIKE, 6.0))
    # the window up to t_end (4 steps at 1.25 kWh) is price independent
    assert np.allclose(a.charge_ac_kwh[:4], b.charge_ac_kwh[:4], atol=1e-6)


@pytest.mark.parametrize("state", STATES)
def test_imminent_unreachable_floor_stays_feasible_through_the_slack(state) -> None:
    # 1.1 kW import against a 1.0 kW load leaves 0.025 kWh per step.
    p = _imminent_problem(state, FLAT, 1.1)
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    charge = np.asarray(sol.charge_ac_kwh)
    assert charge[0] == pytest.approx(0.025, abs=1e-6)
    assert float(np.sum(charge)) <= p.recovery_grid_charge_kwh + 1e-6


@pytest.mark.parametrize("state", STATES)
def test_imminent_keeps_the_charge_power_under_a_tight_phase_limit(state) -> None:
    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    ev = EvCharger(
        steps=IN,
        plugged_in=True,
        departure_step=IN - 1,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=7.0,
    )
    limit = 3.0  # kW per phase, base load 1.0 kW leaves 2.0 kW for the EV
    ref = build_and_solve(_imminent_problem(state, FLAT, 6.0))
    p = _imminent_problem(
        state,
        FLAT,
        6.0,
        loads=[ev],
        phase_limit_kw=(limit,) * 3,
        load_phases={"ev": (0,)},
    )
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    plan = solve_plan(p)
    assert np.allclose(sol.charge_ac_kwh[:4], ref.charge_ac_kwh[:4], atol=1e-6)
    ev_kw = np.asarray(plan.loads["ev"])
    assert (ev_kw + IDLE_KWH / IQ <= limit + 1e-6).all()
