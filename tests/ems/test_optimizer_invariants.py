"""Optimizer invariants on synthetic days, plus an exact brute-force cross-check."""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    build_and_solve,
    clamp_exports,
)
from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffRules,
    quarter_prices,
)

from .fixtures import synthetic as syn

INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)


def _day_problem(seed: int, days: int = 1, *, wear: float = 0.0, **kw) -> Problem:
    n = syn.STEPS_PER_DAY * days
    battery = BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=wear)
    imp, exp = quarter_prices(
        syn.prices(seed, days, **kw),
        TariffRules(energy_tax=0.10, purchase_margin=0.015, export_adjustment=0.0182),
    )
    return Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=exp,
        load_kwh=syn.load(seed + 1, days),
        pv_kwh=syn.pv(seed + 2, days, cloud=0.3),
        battery=battery,
        inverter=INV,
        soc0_kwh=5.0,
        terminal=TerminalValue.constant(battery.usable_kwh, 0.10),
    )


def test_fixtures_deterministic() -> None:
    for gen in (syn.prices, syn.pv, syn.load):
        assert gen(7, 2) == gen(7, 2)
    assert syn.prices(1) != syn.prices(2)
    assert syn.toy_case(3) == syn.toy_case(3)


@pytest.mark.parametrize("seed", range(5))
def test_balance_and_soc_bounds(seed: int) -> None:
    p = _day_problem(seed, days=2, wear=0.02)
    s = build_and_solve(p)
    lhs = np.asarray(p.load_kwh) + s.charge_ac_kwh + s.export_kwh + s.forced_spill_kwh
    rhs = s.import_kwh + s.pv_used_kwh + s.discharge_ac_kwh
    assert np.max(np.abs(lhs - rhs)) < 1e-6
    b = p.battery
    assert s.soc_kwh.min() >= b.capacity_kwh * b.min_soc_frac - 1e-7
    assert s.soc_kwh.max() <= b.capacity_kwh * b.max_soc_frac + 1e-7


@pytest.mark.parametrize("seed", range(5))
def test_no_simultaneous_charge_discharge_with_wear(seed: int) -> None:
    s = build_and_solve(_day_problem(seed, days=2, wear=0.02))
    assert s.simultaneous_steps == ()


def test_terminal_value_monotone() -> None:
    ends = []
    for slope in (0.0, 0.08, 0.16, 0.30, 0.60):
        p = _day_problem(11, wear=0.02)
        p = Problem(
            **{
                **p.__dict__,
                "terminal": TerminalValue.constant(p.battery.usable_kwh, slope),
            }
        )
        ends.append(build_and_solve(p).end_soc_kwh)
    assert all(b >= a - 1e-7 for a, b in pairwise(ends))
    assert ends[-1] > ends[0] + 1.0


@pytest.mark.parametrize("seed", range(5))
def test_tariff_sanity(seed: int) -> None:
    market = syn.prices(seed, 2, negative_midday=-0.04)
    imp, exp = quarter_prices(
        market,
        TariffRules(energy_tax=0.10, purchase_margin=0.015, export_adjustment=0.0182),
    )
    assert len(imp) == len(exp) == len(market)
    assert all(i >= e for i, e in zip(imp, exp, strict=True))
    assert min(exp) < 0  # negative market prices are not clamped


def test_sunny_days_keep_room_before_negative_window() -> None:
    days = 3
    n = syn.STEPS_PER_DAY * days
    battery = BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.01)
    imp, exp = quarter_prices(
        syn.prices(5, days, negative_midday=-0.08),
        TariffRules(energy_tax=0.10, purchase_margin=0.015, export_adjustment=0.0182),
    )
    p = Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=exp,
        load_kwh=syn.load(6, days),
        pv_kwh=syn.pv(7, days, peak_kwh=1.2, cloud=[0.0, 0.1, 0.0]),
        battery=battery,
        inverter=INV,
        soc0_kwh=battery.capacity_kwh * battery.max_soc_frac,
        terminal=TerminalValue.constant(battery.usable_kwh, 0.10),
    )
    s = build_and_solve(p)
    full = battery.capacity_kwh * battery.max_soc_frac
    for d in range(days):
        start = d * syn.STEPS_PER_DAY + int(11 / syn.STEP_H)
        # SoC at the end of the step before the negative-price window opens
        assert s.soc_kwh[start - 1] < full - 1.0, f"day {d} battery full"


def _brute_force(case: dict) -> float:
    """Exact DP over the 0.5 kWh SoC grid; includes the terminal term."""
    grid = [0.5 * k for k in range(5)]  # 0..2 kWh
    inf = float("inf")
    best = {s: (0.0 if s == case["soc0_kwh"] else inf) for s in grid}
    for t in range(len(case["load_kwh"])):
        nxt = dict.fromkeys(grid, inf)
        for s, c in best.items():
            if c == inf:
                continue
            for s2 in grid:
                if abs(s2 - s) > 1.0 + 1e-12:
                    continue
                net = case["load_kwh"][t] - case["pv_kwh"][t] + (s2 - s)
                price = case["import_price"][t] if net >= 0 else case["export_price"][t]
                nxt[s2] = min(nxt[s2], c + price * net)
        best = nxt
    return min(c - case["slope"] * s for s, c in best.items())


@pytest.mark.parametrize("seed", range(50))
def test_lp_matches_brute_force(seed: int) -> None:
    case = syn.toy_case(seed)
    battery = BatterySpec(
        capacity_kwh=2.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=1.0,
        max_discharge_kw=1.0,
        bands=(EfficiencyBand(1.0, 1.0, 1.0),),
    )
    p = Problem(
        steps=len(case["load_kwh"]),
        step_h=1.0,
        import_price=case["import_price"],
        export_price=case["export_price"],
        load_kwh=case["load_kwh"],
        pv_kwh=case["pv_kwh"],
        battery=battery,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=case["soc0_kwh"],
        terminal=TerminalValue.constant(2.0, case["slope"]),
    )
    lp = build_and_solve(p).objective
    dp = _brute_force(case)
    assert lp <= dp + 1e-7
    assert dp - lp <= 0.01


def _flat_problem(imp: list[float], exp: list[float]) -> Problem:
    n = len(imp)
    return Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=exp,
        load_kwh=[0.2] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0),
        inverter=INV,
        soc0_kwh=5.0,
    )


def test_import_below_export_is_rejected() -> None:
    imp, exp = [0.2] * 4, [0.05] * 4
    imp[2], exp[2] = 0.10, 0.12
    with pytest.raises(ValueError, match=r"step 2"):
        build_and_solve(_flat_problem(imp, exp))


def test_equal_import_and_export_is_accepted() -> None:
    s = build_and_solve(_flat_problem([0.1] * 4, [0.1] * 4))
    assert s.status == "Optimal"


def test_clamp_exports() -> None:
    imp = [0.10, 0.20, 0.30, 0.05]
    exp = [0.12, 0.20, 0.05, 0.05]
    out, n = clamp_exports(imp, exp)
    assert out == [0.10, 0.20, 0.05, 0.05]
    assert n == 1
    out2, n2 = clamp_exports([0.1, 0.1], [0.2, 0.3])
    assert (out2, n2) == ([0.1, 0.1], 2)
    with pytest.raises(ValueError, match="same length"):
        clamp_exports([0.1], [0.1, 0.2])


def test_battery_simultaneity_is_excluded_from_the_final_plan() -> None:
    n = 16
    p = Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=[-0.10] * 8 + [0.2] * 8,
        export_price=[-0.20] * n,
        load_kwh=[0.0] * 8 + [0.5] * 8,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0),
        inverter=INV,
        soc0_kwh=5.0,
    )
    s = build_and_solve(p)
    assert s.status == "Optimal"
    assert s.simultaneous_steps == ()
    both = (s.charge_ac_kwh > 1e-6) & (s.discharge_ac_kwh > 1e-6)
    assert not both.any()


def test_capped_plan_passes_check_plan() -> None:
    from custom_components.alpha_ems_manager.ems.execution.capability import (
        ActuatorCapability,
    )
    from custom_components.alpha_ems_manager.ems.execution.executability import (
        check_plan,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    p = _day_problem(3)
    cap = ActuatorCapability.from_specs(p.battery, p.inverter, None)
    capped = Problem(
        **{
            **p.__dict__,
            "max_battery_ac_kw": 2.0,
            "curtail_write_path": False,
            "grid_charge_write_path": True,
        }
    )
    plan = solve_plan(capped)
    assert max(s.charge_ac_kwh for s in plan.steps) <= 2.0 * syn.STEP_H + 1e-9
    assert max(s.discharge_ac_kwh for s in plan.steps) <= 2.0 * syn.STEP_H + 1e-9
    errors = [
        v
        for v in check_plan(plan, cap.plan_limits(), p.import_price, syn.STEP_H)
        if v.severity == "error"
    ]
    assert errors == []


def test_unset_pv_only_charge_leaves_the_lp_unchanged() -> None:
    from dataclasses import replace

    p = _day_problem(3)
    base = build_and_solve(p)
    for flag in (None, [False] * p.steps):
        sol = build_and_solve(replace(p, pv_only_charge=flag))
        assert sol.objective == pytest.approx(base.objective, abs=1e-9)
        for name in ("import_kwh", "export_kwh", "charge_ac_kwh", "soc_kwh"):
            np.testing.assert_allclose(getattr(sol, name), getattr(base, name))


def test_flagged_steps_charge_only_from_pv() -> None:
    from dataclasses import replace

    p = _day_problem(5)
    flags = [t % 3 != 0 for t in range(p.steps)]
    sol = build_and_solve(replace(p, pv_only_charge=flags))
    for t, f in enumerate(flags):
        if f:
            assert sol.charge_ac_kwh[t] <= sol.pv_used_kwh[t] + 1e-6


def _blocked_ok(sol, tol: float = 1e-6) -> None:
    # grid_charge is not on RawSolution: charge_ac above pv_used is grid charge.
    assert np.all(sol.export_kwh <= sol.pv_used_kwh + tol)
    assert np.all(sol.charge_ac_kwh <= sol.pv_used_kwh + tol)


def test_block_arbitrage_default_is_unchanged() -> None:
    from dataclasses import replace

    p = _day_problem(3)
    base = build_and_solve(p)
    sol = build_and_solve(replace(p, block_arbitrage=False))
    assert sol.objective == pytest.approx(base.objective, abs=1e-9)
    np.testing.assert_allclose(sol.export_kwh, base.export_kwh)


@pytest.mark.parametrize("seed", range(5))
def test_block_arbitrage_charges_and_exports_only_pv(seed: int) -> None:
    from dataclasses import replace

    sol = build_and_solve(replace(_day_problem(seed), block_arbitrage=True))
    _blocked_ok(sol)


def test_block_arbitrage_case_high_soc_with_cheaper_window_later() -> None:
    """13-12: SoC ~90 %, a clearly cheaper window later, no confirmed tariff."""
    n = 96
    imp = [0.40] * 48 + [0.05] * 24 + [0.40] * 24
    exp = [0.02] * n
    battery = BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0)
    p = Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=exp,
        load_kwh=[0.2] * n,
        pv_kwh=[0.0] * n,
        battery=battery,
        inverter=INV,
        soc0_kwh=0.9 * battery.capacity_kwh,
        block_arbitrage=True,
    )
    sol = build_and_solve(p)
    _blocked_ok(sol)
    assert float(np.sum(sol.export_kwh)) == pytest.approx(0.0, abs=1e-6)
    assert float(np.sum(sol.charge_ac_kwh)) == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize("seed", range(5))
def test_lp_optimum_benefit_versus_restricted_alternative_is_non_negative(
    seed: int,
) -> None:
    """The LP optimum never costs more than a feasible (restricted) alternative."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
        ActionCost,
        decision_benefit,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    p = _day_problem(seed, wear=0.02)
    # Near-idle battery: same limits, only the power caps tightened.
    idle_p = replace(
        p,
        battery=replace(p.battery, max_charge_kw=1e-3, max_discharge_kw=1e-3),
    )
    # The LP objective already is import - export + wear - terminal value.
    chosen = ActionCost("lp", build_and_solve(p).objective)
    idle = ActionCost("idle", build_and_solve(idle_p).objective)
    r = decision_benefit(chosen, [idle], TariffAssessment(True))
    assert r.benefit_eur is not None
    assert r.benefit_eur >= 0.0
    assert r.alternative == "idle"


def test_netting_haircut_plans_no_grid_charge_then_export_cycle() -> None:
    n = 32
    imp = [0.2] * n
    p = Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=[i - 0.0001 for i in imp],
        load_kwh=[0.2] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0),
        inverter=INV,
        soc0_kwh=5.0,
    )
    s = build_and_solve(p)
    assert s.status == "Optimal"
    assert float(np.sum(s.export_kwh)) < 1e-6


def _netting_pv_problem(haircut: float) -> Problem:
    # PV surplus early at a low price, load later at a high price, zero wear.
    n = 32
    imp = [0.2] * 16 + [0.4] * 16
    return Problem(
        steps=n,
        step_h=syn.STEP_H,
        import_price=imp,
        export_price=[i - haircut for i in imp],
        load_kwh=[0.1] * 16 + [0.5] * 16,
        pv_kwh=[0.6] * 8 + [0.0] * 24,
        battery=BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0),
        inverter=INV,
        soc0_kwh=1.0,
    )


def test_netting_haircut_keeps_pv_self_consumption_via_the_battery() -> None:
    s = build_and_solve(_netting_pv_problem(0.0001))
    ref = build_and_solve(_netting_pv_problem(0.0))
    assert s.status == "Optimal"
    # The PV surplus is stored and discharged against the later load ...
    assert float(np.sum(s.charge_ac_kwh[:8])) > 1.0
    assert float(np.sum(s.discharge_ac_kwh[16:])) > 1.0
    # ... so the late import falls below the bare load of 8 kWh.
    assert float(np.sum(s.import_kwh[16:])) < 8.0 - 1.0
    # The haircut leaves the plan unchanged within tolerance.
    assert float(np.sum(s.import_kwh)) == pytest.approx(
        float(np.sum(ref.import_kwh)), abs=1e-3
    )
    assert float(np.sum(s.discharge_ac_kwh)) == pytest.approx(
        float(np.sum(ref.discharge_ac_kwh)), abs=1e-3
    )


# Optimal objective (EUR) of the battery-only problems below, solved with the
# beta.64 code (ba50624, before the phase and comfort rows). The LP has several
# equal-cost optima, so HiGHS may return a different vertex (or different last
# float bits) per CPU; a hash of the full plan was host-dependent. The objective
# is unique, and the hard per-quarter invariants hold for every optimum.
_BETA64_OBJECTIVE_EUR = {
    0: -1.7364930931973783,
    3: -1.7518010445654177,
}
# A thousandth of a cent: far above solver noise, far below any real plan change.
_OBJECTIVE_TOL_EUR = 1e-5
_KWH_TOL = 1e-6


def _assert_battery_plan_invariants(problem: Problem, plan) -> None:
    b = problem.battery
    floor = b.capacity_kwh * b.min_soc_frac
    ceiling = b.capacity_kwh * b.max_soc_frac
    charge_cap = b.max_charge_kw * problem.step_h
    discharge_cap = b.max_discharge_kw * problem.step_h
    inverter_cap = problem.inverter.max_ac_kw * problem.step_h
    prev_soc = problem.soc0_kwh
    assert len(plan.steps) == problem.steps
    for t, s in enumerate(plan.steps):
        # SoC stays within its bounds; the minimum SoC is the reserve floor.
        assert floor - _KWH_TOL <= s.soc_kwh <= ceiling + _KWH_TOL, t
        # Battery power limits, no simultaneous charge and discharge.
        assert -_KWH_TOL <= s.charge_ac_kwh <= charge_cap + _KWH_TOL, t
        assert -_KWH_TOL <= s.discharge_ac_kwh <= discharge_cap + _KWH_TOL, t
        assert min(s.charge_ac_kwh, s.discharge_ac_kwh) <= _KWH_TOL, t
        # No discharge (and so no battery export) from a quarter starting at the floor.
        if prev_soc <= floor + _KWH_TOL:
            assert s.discharge_ac_kwh <= _KWH_TOL, t
        # Inverter AC limit; PV use within the forecast; no grid-to-grid export.
        assert (
            s.pv_used_kwh + s.discharge_ac_kwh - s.spill_kwh <= inverter_cap + _KWH_TOL
        ), t
        assert s.pv_used_kwh <= problem.pv_kwh[t] + _KWH_TOL, t
        assert s.export_kwh <= s.pv_used_kwh + s.discharge_ac_kwh + _KWH_TOL, t
        # Energy balance of the quarter.
        supply = s.import_kwh + s.pv_used_kwh + s.discharge_ac_kwh
        demand = problem.load_kwh[t] + s.charge_ac_kwh + s.export_kwh + s.spill_kwh
        assert supply == pytest.approx(demand, abs=_KWH_TOL), t
        prev_soc = s.soc_kwh
    assert plan.end_soc_kwh == pytest.approx(prev_soc, abs=_KWH_TOL)


@pytest.mark.parametrize("seed", sorted(_BETA64_OBJECTIVE_EUR))
def test_battery_only_plan_equals_beta64(seed: int) -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    base = _day_problem(seed, wear=0.02)
    plan = solve_plan(base)
    assert plan.status == "Optimal"
    assert plan.objective_eur == pytest.approx(
        _BETA64_OBJECTIVE_EUR[seed], abs=_OBJECTIVE_TOL_EUR
    )
    assert plan.breakdown.total_eur == pytest.approx(
        plan.objective_eur, abs=_OBJECTIVE_TOL_EUR
    )
    _assert_battery_plan_invariants(base, plan)
    assert "comfort_slack_kwh" not in plan.to_dict()
    # Explicitly empty new inputs change nothing either.
    explicit = Problem(**{**base.__dict__, "phase_limit_kw": None, "comfort": ()})
    assert solve_plan(explicit).to_dict() == plan.to_dict()
