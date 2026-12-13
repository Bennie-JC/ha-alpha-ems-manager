"""Property test: every LP quarter is steerable in the control simulator.

Seeded ``random`` over invented scenarios (no installation data). Hypothesis is
not a test dependency of this repo, so the property runs over a fixed number of
generated cases from a fixed seed. That keeps it deterministic and fast.

Per case: build a ``Problem``, solve, translate to quarter rows, run the
battery rows through ``simulate_commands`` and assert every quarter is either
steerable (delivered AC energy within tolerance of the plan) or an explicit
hold/native row, and that ``check_plan`` reports no errors.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime

from custom_components.alpha_ems_manager.battery import (
    BatteryRequest,
    build_limits,
    build_state,
    static_reserve,
)
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.capability import (
    ActuatorCapability,
)
from custom_components.alpha_ems_manager.ems.execution.executability import (
    check_plan,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_EXPORT,
    RowSpec,
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.hold_rounding import (
    round_to_hold,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import PlanResult
from custom_components.alpha_ems_manager.simulation import (
    ControlRow,
    ControlSimConfig,
    simulate_commands,
)

SEED = 598
CASES = 40
STEP_H = 0.25
TOL_KWH = 0.0251  # one power step (0.1 kW) over a quarter
NOW = datetime(2030, 1, 1, 0, 0, tzinfo=UTC)

BATTERY = BatterySpec(capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0)
INVERTER = InverterSpec(max_ac_kw=8.0, curtail_supported=False)
CAP = ActuatorCapability.from_specs(BATTERY, INVERTER, None)


def _scenario(rng: random.Random) -> tuple[Problem, float]:
    """Invented prices (some negative), PV, load and a start SoC in 0-100 %."""
    n = rng.randint(8, 24)
    base = rng.uniform(0.05, 0.30)
    imp = [round(base + rng.uniform(-0.25, 0.25), 4) for _ in range(n)]
    exp = [round(p - rng.uniform(0.02, 0.15), 4) for p in imp]
    peak = rng.uniform(0.0, 1.5)
    pv = [round(max(0.0, peak * rng.uniform(0.0, 1.0)), 4) for _ in range(n)]
    load = [round(rng.uniform(0.02, 0.5), 4) for _ in range(n)]
    soc_pct = rng.uniform(0.0, 100.0)
    lo = BATTERY.capacity_kwh * BATTERY.min_soc_frac
    hi = BATTERY.capacity_kwh * BATTERY.max_soc_frac
    soc0 = min(max(soc_pct / 100.0 * BATTERY.capacity_kwh, lo), hi)
    problem = Problem(
        steps=n,
        step_h=STEP_H,
        import_price=imp,
        export_price=exp,
        load_kwh=load,
        pv_kwh=pv,
        battery=BATTERY,
        inverter=INVERTER,
        soc0_kwh=soc0,
    )
    return problem, soc0


def _simulate(rows: tuple[RowSpec, ...], soc0_kwh: float):
    limits, why = build_limits(
        capacity_kwh=BATTERY.capacity_kwh,
        max_charge_kw=BATTERY.max_charge_kw,
        max_discharge_kw=BATTERY.max_discharge_kw,
        round_trip_efficiency_percent=100.0,
    )
    assert limits is not None, why
    state = build_state(
        soc_percent=soc0_kwh / BATTERY.capacity_kwh * 100.0,
        limits=limits,
        reserve=static_reserve(BATTERY.min_soc_frac * 100.0),
    )
    assert state is not None
    control_rows: list[ControlRow] = []
    for i, row in enumerate(rows):
        kw = row.battery_kwh / STEP_H
        if row.not_executable is not None or kw <= 0.0:
            request = BatteryRequest.idle()
        elif row.action == ACTION_CHARGE:
            request = BatteryRequest.charge(kw)
        elif row.action == ACTION_EXPORT:
            request = BatteryRequest.discharge(kw)
        else:
            request = BatteryRequest.idle()
        control_rows.append(ControlRow(i, request))
    return simulate_commands(state, control_rows, ControlSimConfig(CAP, latency_s=0.0))


def plan_steerability_problems(
    plan: PlanResult, soc0_kwh: float, soc_slack_kwh: float = 0.0
) -> list[str]:
    """Every reason ``plan`` is not steerable; empty when it is.

    ``soc_slack_kwh`` widens the SoC window: rounding a sub-minimum quarter to
    hold moves the SoC by less than the controllable minimum (documented in
    ``hold_rounding``), and that is the accepted cost of the rounding.
    """
    problems: list[str] = []
    limits = CAP.plan_limits()
    limits = replace(
        limits,
        soc_min_kwh=limits.soc_min_kwh - soc_slack_kwh,
        soc_max_kwh=limits.soc_max_kwh + soc_slack_kwh,
    )
    errors = [
        v
        for v in check_plan(plan, limits, [0.0] * len(plan.steps), STEP_H)
        if v.severity == "error"
    ]
    problems += [f"check_plan: {v}" for v in errors]
    # The property is about the LP plan itself, so no dwell smoothing here.
    # Nor the PV-charge gate: PV-sourced charge stays a charge row here, because
    # the property is whether the LP's own SoC path is reachable.
    rows = plan_to_quarter_rows(
        plan, NOW, smooth_battery_states=False, pv_charge_executable=True
    )
    result = _simulate(rows, soc0_kwh)
    for row, quarter in zip(rows, result.quarters, strict=True):
        native = row.not_executable is not None or row.action not in (
            ACTION_CHARGE,
            ACTION_EXPORT,
        )
        if native:
            continue  # explicit hold / native row: the device is not commanded
        if abs(quarter.delivered_kwh - row.battery_kwh) > TOL_KWH:
            problems.append(
                f"quarter {quarter.index}: planned {row.battery_kwh:.4f} kWh, "
                f"delivered {quarter.delivered_kwh:.4f} kWh "
                f"({quarter.not_steerable_reason})"
            )
    return problems


def _steerable_plan() -> tuple[PlanResult, float]:
    """A deliberately steerable invented plan: cheap night, dear evening."""
    n = 8
    imp = [0.05] * 4 + [0.45] * 4
    problem = Problem(
        steps=n,
        step_h=STEP_H,
        import_price=imp,
        export_price=[0.03] * 4 + [0.40] * 4,
        load_kwh=[0.1] * n,
        pv_kwh=[0.0] * n,
        battery=BATTERY,
        inverter=INVERTER,
        soc0_kwh=2.0,
    )
    return solve_plan(problem), 2.0


def test_steerable_plan_passes_the_helper() -> None:
    plan, soc0 = _steerable_plan()
    assert any(s.charge_ac_kwh > 0.1 for s in plan.steps)
    assert plan_steerability_problems(plan, soc0) == []


def test_every_lp_quarter_is_steerable() -> None:
    rng = random.Random(SEED)
    failures: list[str] = []
    for case in range(CASES):
        problem, soc0 = _scenario(rng)
        plan, held = round_to_hold(solve_plan(problem), CAP, problem)
        slack = len(held) * CAP.min_controllable_quarter_kwh
        found = plan_steerability_problems(plan, soc0, slack)
        failures += [f"case {case}: {p}" for p in found]
    assert not failures, "\n".join(failures[:10])


def test_unrounded_lp_plan_is_not_always_steerable() -> None:
    """The rounding is what makes the property hold: without it a case fails."""
    rng = random.Random(SEED)
    unrounded = 0
    for _ in range(CASES):
        problem, soc0 = _scenario(rng)
        if plan_steerability_problems(solve_plan(problem), soc0):
            unrounded += 1
    assert unrounded > 0
