"""LP versus plain self-consumption on synthetic 3-day profiles (invented data)."""

from __future__ import annotations

import dataclasses
import math

import pytest

from custom_components.alpha_ems_manager.ems.insight.self_consumption_compare import (
    Pessimism,
    compare_with_self_consumption,
    lp_result,
    pessimistic_battery,
    simulate_self_consumption,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from tests.ems.lp_scenario_helpers import STEPS_PER_DAY, battery, make_problem

TOL = 1e-4
DAYS = 3
TERMINAL_SLOPE = 0.12


def _hour(t: int) -> float:
    return (t % STEPS_PER_DAY) / 4.0


def _day_profile(kind: str, t: int) -> tuple[float, float]:
    """(import, export) price for quarter ``t`` of a synthetic day."""
    h = _hour(t)
    if kind == "flat":
        return 0.25, 0.25
    low, high = (0.05, 0.45) if kind == "high" else (0.22, 0.26)
    cheap = h < 6 or 11 <= h < 15
    peak = 17 <= h < 21
    price = low if cheap else high if peak else (low + high) / 2
    return price, max(price - 0.02, 0.0)


def _inputs(kinds: tuple[str, ...], pv_scale: float = 1.0):
    imp, exp, load, pv = [], [], [], []
    for d, kind in enumerate(kinds):
        for q in range(STEPS_PER_DAY):
            t = d * STEPS_PER_DAY + q
            i, e = _day_profile(kind, t)
            imp.append(i)
            exp.append(e)
            h = _hour(t)
            load.append((0.12 + (0.25 if 17 <= h < 22 else 0.0)) * 1.0)
            sun = max(0.0, math.sin(math.pi * (h - 7) / 10)) if 7 <= h <= 17 else 0.0
            pv.append(0.45 * sun * pv_scale)
    return imp, exp, load, pv


def _problem(kinds, wear=0.02, pv_scale=1.0, soc0=2.0):
    bat = battery(wear=wear)
    imp, exp, load, pv = _inputs(kinds, pv_scale)
    terminal = TerminalValue.constant(bat.usable_kwh, TERMINAL_SLOPE)
    return make_problem(imp, exp, load, pv, bat, soc0, terminal)


def test_model_parity_lp_objective_equals_shared_accounting():
    problem = _problem(("high", "flat", "low"))
    sol = build_and_solve(problem)
    res = lp_result(problem, sol)
    assert res.net_eur == pytest.approx(-sol.objective, abs=TOL)
    assert res.end_soc_kwh == pytest.approx(sol.end_soc_kwh)


def test_self_consumption_never_trades_or_grid_charges():
    # No PV: a high-spread day still gives no grid charging and no export.
    problem = _problem(("high", "high", "high"), pv_scale=0.0, soc0=3.0)
    sc = simulate_self_consumption(problem)
    assert sc.charge_ac_kwh == 0.0
    assert sc.export_revenue_eur == 0.0
    # With PV, charging never exceeds the surplus.
    with_pv = _problem(("high", "high", "high"))
    surplus = sum(
        max(p - ld, 0.0) for p, ld in zip(with_pv.pv_kwh, with_pv.load_kwh, strict=True)
    )
    assert simulate_self_consumption(with_pv).charge_ac_kwh <= surplus + TOL


def test_high_spread_lp_beats_self_consumption_net_of_wear_and_losses():
    problem = _problem(("high", "high", "high"), pv_scale=0.3)
    cmp = compare_with_self_consumption(problem)
    assert cmp.nominal.lp_advantage_eur > 0.5
    assert cmp.nominal.lp.wear_eur > 0
    assert cmp.nominal.lp.cycles > cmp.nominal.self_consumption.cycles
    # Both strategies report their end SoC.
    assert cmp.nominal.lp.end_soc_kwh >= 0
    assert cmp.nominal.self_consumption.end_soc_kwh >= 0


def test_flat_prices_lp_not_better_and_no_grid_cycling():
    problem = _problem(("flat", "flat", "flat"), pv_scale=0.0)
    sol = build_and_solve(problem)
    cmp = compare_with_self_consumption(problem, sol)
    assert abs(cmp.nominal.lp_advantage_eur) <= TOL * 10
    # No grid cycling: nothing is charged without PV and without a spread.
    assert float(sol.charge_ac_kwh.sum()) <= TOL


def test_flat_prices_with_pv_lp_avoids_needless_cycling_of_the_baseline():
    # Export equals import, so storing PV surplus only loses energy to
    # efficiency and wear: the LP exports it and the baseline pays for cycling.
    problem = _problem(("flat", "flat", "flat"))
    cmp = compare_with_self_consumption(problem)
    assert cmp.nominal.lp_advantage_eur > 0
    assert cmp.nominal.lp.cycles < cmp.nominal.self_consumption.cycles


def test_low_spread_lp_idles_when_losses_and_wear_exceed_spread():
    problem = _problem(("low", "low", "low"), wear=0.03, pv_scale=0.0, soc0=4.0)
    sol = build_and_solve(problem)
    cmp = compare_with_self_consumption(problem, sol)
    assert float(sol.charge_ac_kwh.sum()) < 1e-6
    assert cmp.nominal.lp_advantage_eur >= -TOL


def test_fewer_cycles_give_higher_net_than_more_cycles():
    problem = _problem(("low", "low", "low"), wear=0.03, pv_scale=0.0)
    wear_free = _problem(("low", "low", "low"), wear=0.0, pv_scale=0.0)
    few = lp_result(problem, build_and_solve(problem))
    # The wear-blind plan cycles more; value it with the true wear.
    many = lp_result(problem, build_and_solve(wear_free))
    assert many.cycles > few.cycles
    assert few.net_eur > many.net_eur


def test_pessimistic_output_present_and_worse_for_the_battery_use():
    problem = _problem(("high", "high", "high"), pv_scale=0.3)
    cmp = compare_with_self_consumption(problem, pessimism=Pessimism(0.9, 2.0))
    assert cmp.pessimism == Pessimism(0.9, 2.0)
    assert cmp.pessimistic.lp.net_eur < cmp.nominal.lp.net_eur
    assert cmp.pessimistic.lp_advantage_eur <= cmp.nominal.lp_advantage_eur + TOL
    worse = pessimistic_battery(problem.battery, cmp.pessimism)
    assert worse.wear_eur_per_dc_kwh == pytest.approx(0.04)
    assert worse.bands[0].eta_charge == pytest.approx(0.95 * 0.9)


def test_end_soc_valued_with_terminal_model_for_idle_battery():
    problem = _problem(("flat",), pv_scale=0.0, soc0=4.0)
    sc = simulate_self_consumption(problem)
    assert sc.end_value_eur == pytest.approx(problem.terminal.value(sc.end_soc_kwh))
    no_term = make_problem(
        problem.import_price,
        problem.export_price,
        problem.load_kwh,
        problem.pv_kwh,
        problem.battery,
        4.0,
    )
    sc2 = simulate_self_consumption(no_term, soc_value_eur_kwh=0.1)
    assert sc2.end_value_eur == pytest.approx(0.1 * sc2.end_soc_kwh)


def test_pessimism_rejects_bad_factors():
    with pytest.raises(ValueError, match="must be"):
        Pessimism(efficiency_factor=1.1)
    with pytest.raises(ValueError, match="must be"):
        Pessimism(wear_factor=0.5)


def test_flex_load_default_is_zero_and_length_is_checked():
    problem = _problem(("flat",))
    zeros = [0.0] * problem.steps
    base = simulate_self_consumption(problem, 0.0)
    same = simulate_self_consumption(problem, 0.0, zeros)
    assert same.net_eur == base.net_eur
    with pytest.raises(ValueError, match="flex_load_kwh"):
        simulate_self_consumption(problem, 0.0, [0.0])


def test_flex_load_is_added_to_the_step_load():
    problem = _problem(("flat",), pv_scale=0.0, soc0=0.0)
    flex = [0.3] * problem.steps
    base = simulate_self_consumption(problem, 0.0)
    more = simulate_self_consumption(problem, 0.0, flex)
    assert more.import_cost_eur > base.import_cost_eur


def _floor_problem(floor, soc0, pv_scale=0.0, standby=0.0, kinds=("flat",)):
    bat = battery()
    if standby:
        bat = dataclasses.replace(bat, standby_kw=standby)
    imp, exp, load, pv = _inputs(kinds, pv_scale)
    terminal = TerminalValue.constant(bat.usable_kwh, TERMINAL_SLOPE)
    problem = make_problem(imp, exp, load, pv, bat, soc0, terminal)
    if floor is not None:
        problem = dataclasses.replace(
            problem,
            emergency_floor_frac=tuple(
                floor[t] if isinstance(floor, list) else floor
                for t in range(problem.steps)
            ),
        )
    return problem


def test_reserve_floor_is_never_breached_by_the_reference():
    # AC-1: 8 kWh, floor 40 % = 3.2 kWh, start 50 % = 4.0 kWh, no PV.
    problem = _floor_problem(0.40, 4.0)
    sc = simulate_self_consumption(problem)
    assert sc.end_soc_kwh >= 3.2 - 1e-9
    assert sc.end_soc_kwh == pytest.approx(3.2)
    no_floor = simulate_self_consumption(_floor_problem(None, 4.0))
    assert no_floor.end_soc_kwh < 3.2


def test_start_soc_below_floor_is_not_raised_by_standby_clamp():
    # AC-2: floor 40 %, start 1.0 kWh, standby only drains.
    problem = _floor_problem(0.40, 1.0, standby=0.4)
    sc = simulate_self_consumption(problem)
    assert sc.end_soc_kwh <= 1.0 + 1e-9
    assert sc.discharge_ac_kwh == 0.0


def test_none_reserve_matches_zero_reserve_and_legacy_result():
    # AC-3: None and a floor at or below the physical floor are identical.
    base = simulate_self_consumption(_floor_problem(None, 4.0, 0.5, 0.05))
    zero = simulate_self_consumption(_floor_problem(0.0, 4.0, 0.5, 0.05))
    assert zero == base


def test_unreachable_or_oversized_reserve_is_bounded():
    # AC-4: 120 % is capped to max_soc; 0.9 with no PV and soc0 2.0 is capped
    # to the start SoC. Neither makes the reference invalid.
    big = simulate_self_consumption(_floor_problem(1.2, 4.0))
    assert big.end_soc_kwh == pytest.approx(4.0)
    high = simulate_self_consumption(_floor_problem(0.9, 2.0))
    assert high.end_soc_kwh == pytest.approx(2.0)
    assert high.discharge_ac_kwh == 0.0
    capped = _floor_problem(1.0, 2.0)
    bat = dataclasses.replace(capped.battery, max_soc_frac=0.8)
    res = simulate_self_consumption(dataclasses.replace(capped, battery=bat))
    assert res.end_soc_kwh <= 8.0 * 0.8 + 1e-9


def test_rising_per_step_floor_stops_discharge_when_it_rises():
    problem = _floor_problem(None, 4.0)
    n = problem.steps
    floor = [0.10] * (n // 2) + [0.45] * (n - n // 2)
    sc = simulate_self_consumption(_floor_problem(floor, 4.0))
    free = simulate_self_consumption(problem)
    assert sc.end_soc_kwh >= 8.0 * 0.45 - 1e-9 or sc.end_soc_kwh >= free.end_soc_kwh
    assert sc.end_soc_kwh > free.end_soc_kwh


def test_end_value_keeps_the_physical_floor_as_terminal_reference():
    # AC-5: the terminal value is measured from min_soc_frac, as in the LP,
    # so the emergency floor does not move the reference point.
    problem = _floor_problem(0.40, 4.0)
    sc = simulate_self_consumption(problem)
    lo = problem.battery.capacity_kwh * problem.battery.min_soc_frac
    assert sc.end_value_eur == pytest.approx(
        problem.terminal.value(sc.end_soc_kwh - lo)
    )
