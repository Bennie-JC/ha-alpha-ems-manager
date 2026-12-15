"""Objective-function audit: every LP term must be load-bearing (invented data).

Per term a base scenario is built, the term is removed or changed, and the
decision (the set of charge and discharge quarters) must differ. A margin well
above solver noise is used: the compared sets are asserted by size, not by an
exact schedule. Prices come from ``quarter_prices`` with synthetic rules.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import RawSolution
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    TariffRules,
    quarter_prices,
)

from .lp_scenario_helpers import STEPS_PER_DAY, make_problem, net_return, no_battery

MIN_KWH = 0.01
N = STEPS_PER_DAY
HALF = N // 2

# Market price (EUR/kWh): cheap first half, dearer second half.
LOW, HIGH = 0.10, 0.1225
MARKET = [LOW] * HALF + [HIGH] * HALF

RULES = TariffRules(
    energy_tax=0.10, purchase_margin=0.02, export_adjustment=0.0182, vat=0.21
)
NO_TAX_VAT = replace(RULES, energy_tax=0.0, vat=0.0)


def _bat(eta_c: float = 0.95, eta_d: float = 0.95, wear: float = 0.005) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=8.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, eta_c, eta_d),),
        wear_eur_per_dc_kwh=wear,
    )


def _solve(market, rules, bat, load=0.2, soc0=0.0, terminal=None) -> RawSolution:
    imp, exp = quarter_prices(market, rules)
    sol = build_and_solve(
        make_problem(
            imp, exp, [load] * len(market), [0.0] * len(market), bat, soc0, terminal
        )
    )
    assert sol.status == "Optimal"
    return sol


def _steps(sol: RawSolution) -> tuple[frozenset[int], frozenset[int]]:
    charge = frozenset(t for t, v in enumerate(sol.charge_ac_kwh) if v > MIN_KWH)
    dis = frozenset(t for t, v in enumerate(sol.discharge_ac_kwh) if v > MIN_KWH)
    return charge, dis


def test_import_price_tax_and_vat_change_the_decision():
    # Base: all-in spread too small to pay for the losses. Without tax and VAT
    # the same market spread is worth shifting.
    base = _steps(_solve(MARKET, RULES, _bat()))
    mutated = _steps(_solve(MARKET, NO_TAX_VAT, _bat()))
    assert base == (frozenset(), frozenset())
    assert len(mutated[0]) >= 4 and len(mutated[1]) >= 4


def test_feed_in_rule_changes_export_discharge():
    # Full battery, no load, market peak in the second half: with a market-based
    # feed-in the battery exports in the peak, a high feed-in fee stops it.
    market = [0.05] * HALF + [0.40] * HALF
    paying = replace(RULES, export_adjustment=0.0)
    poor = replace(paying, feed_in_fee=0.60)
    base = _steps(_solve(market, paying, _bat(), load=0.0, soc0=8.0))
    mutated = _steps(_solve(market, poor, _bat(), load=0.0, soc0=8.0))
    assert len(base[1]) >= 4
    assert mutated[1] == frozenset()


def test_charge_efficiency_changes_the_decision():
    ideal = _steps(_solve(MARKET, NO_TAX_VAT, _bat(eta_c=1.0, eta_d=1.0, wear=0.0)))
    lossy = _steps(_solve(MARKET, NO_TAX_VAT, _bat(eta_c=0.80, eta_d=1.0, wear=0.0)))
    assert len(ideal[0]) >= 4 and len(ideal[1]) >= 4
    assert lossy == (frozenset(), frozenset())


def test_discharge_efficiency_changes_the_decision():
    ideal = _steps(_solve(MARKET, NO_TAX_VAT, _bat(eta_c=1.0, eta_d=1.0, wear=0.0)))
    lossy = _steps(_solve(MARKET, NO_TAX_VAT, _bat(eta_c=1.0, eta_d=0.80, wear=0.0)))
    assert len(ideal[0]) >= 4 and len(ideal[1]) >= 4
    assert lossy == (frozenset(), frozenset())


def test_wear_per_kwh_changes_the_decision():
    free = _steps(_solve(MARKET, NO_TAX_VAT, _bat(wear=0.0)))
    worn = _steps(_solve(MARKET, NO_TAX_VAT, _bat(wear=0.05)))
    assert len(free[0]) >= 4 and len(free[1]) >= 4
    assert worn == (frozenset(), frozenset())


def test_equal_prices_with_wear_never_charge_then_discharge():
    price = [0.25] * N
    pv = [0.0] * 32 + [1.2] * 32 + [0.0] * 32  # midday surplus, evening deficit
    load = [0.15] * 32 + [0.05] * 32 + [0.5] * 32
    # stored energy is worth more than any delivery of it, so holding the
    # mid-range SoC beats discharging it and the no-battery run is comparable
    terminal = TerminalValue(usable_kwh=8.0, breakpoints_kwh=(), slopes_eur_kwh=(0.25,))
    problem = make_problem(price, price, load, pv, _bat(wear=0.03), 4.0, terminal)
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    assert sum(sol.charge_ac_kwh) <= MIN_KWH or sum(sol.discharge_ac_kwh) <= MIN_KWH
    assert abs(net_return(sol) - net_return(no_battery(problem))) < 1e-6


# --- default throughput cost: flat and sub-hurdle curves must not cycle ----------

BASE = 0.20


def _default_wear(eta_c: float, eta_d: float) -> float:
    return wear_dc_from_ac_option(
        DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH, eta_c, eta_d
    )


def _curve(spread: float) -> list[float]:
    return [BASE] * HALF + [BASE + spread] * HALF


def _cycles(spread: float, eta: float, wear: float) -> tuple[int, int]:
    bat = _bat(eta_c=eta, eta_d=eta, wear=wear)
    charge, dis = _steps(_solve(_curve(spread), NO_TAX_VAT, bat))
    return len(charge), len(dis)


def test_the_default_throughput_cost_is_a_non_zero_floor():
    assert DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH == 0.005
    assert _default_wear(1.0, 1.0) == 0.01


def test_flat_curve_never_cycles_with_the_default_wear():
    for eta in (1.0, 0.95):
        assert _cycles(0.0, eta, _default_wear(eta, eta)) == (0, 0)


def test_sub_hurdle_spread_at_unit_efficiency_never_cycles():
    # 0.9 cent spread against 1.0 cent of wear per DC kWh cycled.
    assert _cycles(0.009, 1.0, _default_wear(1.0, 1.0)) == (0, 0)


def test_one_cent_spread_at_realistic_efficiency_never_cycles():
    assert _cycles(0.010, 0.95, _default_wear(0.95, 0.95)) == (0, 0)


def test_default_wear_stops_a_spread_that_cycles_without_wear():
    # Margin per DC kWh is about +0.0037 without wear and -0.0063 with it.
    free = _cycles(0.012, 0.98, 0.0)
    worn = _cycles(0.012, 0.98, _default_wear(0.98, 0.98))
    assert free[0] >= 4 and free[1] >= 4
    assert worn == (0, 0)


def test_a_ten_cent_spread_still_cycles_with_the_default_wear():
    charge, dis = _cycles(0.10, 0.95, _default_wear(0.95, 0.95))
    assert charge >= 4 and dis >= 4


# --- Audit #2194: margin and wear must not double count on grid charging -----

AUDIT_ETA_C = 0.9
AUDIT_PRICES = [0.10, 0.10, 0.80, 0.80, 0.80]  # last step: no load, idle


def _audit_problem(margin: float, wear: float):
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        effective_hurdle,
    )

    bat = BatterySpec(
        capacity_kwh=8.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, AUDIT_ETA_C, 0.95),),
        wear_eur_per_dc_kwh=wear,
    )
    hurdle = effective_hurdle(0.0, 8.0, margin, wear, AUDIT_ETA_C)
    return make_problem(
        AUDIT_PRICES,
        [0.0] * 5,
        [1.0] * 4 + [0.0],
        [0.0] * 5,
        bat,
        0.0,
        hurdle_eur_kwh=hurdle,
    )


def _audit_plan(margin: float, wear: float):
    from custom_components.alpha_ems_manager.ems.optimizer.result import to_plan

    problem = _audit_problem(margin, wear)
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    plan = to_plan(problem, sol)
    grid = sum(s.grid_charge_kwh for s in plan.steps)
    assert grid > 1.0  # the arming situation exists: grid charging happens
    assert any(s.discharge_ac_kwh > 0.5 for s in plan.steps)
    assert abs(plan.end_soc_kwh) < 1e-6  # every charged kWh is also discharged
    return problem, plan, grid


def test_margin_above_wear_is_carried_once_per_grid_kwh() -> None:
    margin, wear = 0.05, 0.02  # wear per AC kWh charged: 0.018 < 0.05
    _, plan, grid = _audit_plan(margin, wear)
    b = plan.breakdown
    assert b.wear_eur == pytest.approx(wear * AUDIT_ETA_C * grid, rel=1e-6)
    assert b.margin_eur + b.wear_eur == pytest.approx(margin * grid, rel=1e-6)


def test_wear_above_margin_is_carried_once_per_grid_kwh() -> None:
    margin, wear = 0.005, 0.05  # wear per AC kWh charged: 0.045 > 0.005
    _, plan, grid = _audit_plan(margin, wear)
    b = plan.breakdown
    assert b.margin_eur == pytest.approx(0.0, abs=1e-9)
    assert b.wear_eur == pytest.approx(wear * AUDIT_ETA_C * grid, rel=1e-6)
    assert b.margin_eur + b.wear_eur == pytest.approx(
        wear * AUDIT_ETA_C * grid, rel=1e-6
    )


@pytest.mark.parametrize(("margin", "wear"), [(0.05, 0.02), (0.005, 0.05)])
def test_hold_rounding_breakdown_equals_lp_breakdown(margin, wear) -> None:
    from dataclasses import replace as dc_replace

    from custom_components.alpha_ems_manager.ems.execution.capability import (
        ActuatorCapability,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.hold_rounding import (
        round_to_hold,
    )

    problem, plan, _ = _audit_plan(margin, wear)
    cap = dc_replace(
        ActuatorCapability.from_specs(problem.battery, problem.inverter, None),
        min_controllable_quarter_kwh=1e-3,
    )
    # Dust (1e-4 kWh) of charge on the idle step makes the rounding rebuild the
    # breakdown from the steps; it must match the LP's own breakdown.
    idle = next(s for s in plan.steps if s.charge_ac_kwh + s.discharge_ac_kwh < 1e-9)
    nudged = tuple(
        dc_replace(s, charge_ac_kwh=1e-4, import_kwh=s.import_kwh + 1e-4)
        if s.step == idle.step
        else s
        for s in plan.steps
    )
    out, reasons = round_to_hold(dc_replace(plan, steps=nudged), cap, problem)
    assert reasons  # the rounding path (and its breakdown rebuild) ran
    for field in ("import_eur", "wear_eur", "margin_eur"):
        assert getattr(out.breakdown, field) == pytest.approx(
            getattr(plan.breakdown, field), abs=1e-6
        ), field
    assert out.breakdown.total_eur == pytest.approx(plan.breakdown.total_eur, abs=1e-6)


@pytest.mark.parametrize("hurdle", [0.0, 0.05, 0.5])
def test_recovery_slack_bound_is_only_an_upper_bound_not_a_cost(hurdle) -> None:
    """``top = max(import) + hurdle`` (model.py) only sizes the slack price.

    The slack is priced above any real cost per kWh, so a reachable floor is
    always recovered from the grid with no slack, whatever the hurdle is. The
    hurdle enters the cost only as ``margin`` on the grid-charged kWh.
    """
    bat = BatterySpec(
        capacity_kwh=8.0,
        min_soc_frac=0.5,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, AUDIT_ETA_C, 0.95),),
        wear_eur_per_dc_kwh=0.02,
    )
    problem = make_problem(
        [0.30] * 8, [0.0] * 8, [0.1] * 8, [0.0] * 8, bat, 1.0, hurdle_eur_kwh=hurdle
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    assert sum(sol.charge_ac_kwh) > 1.0  # the recovery charge happens
    assert sol.recovery_slack_kwh == pytest.approx(0.0, abs=1e-6)
    assert sol.soc_kwh[-1] >= 4.0 - 1e-6
    # The cost carries the hurdle once per grid-charged kWh and nothing more.
    grid = sum(
        max(0.0, c - p) for c, p in zip(sol.charge_ac_kwh, sol.pv_used_kwh, strict=True)
    )
    assert sol.term_values["margin"] == pytest.approx(hurdle * grid, abs=1e-6)


def test_charge_gain_per_ac_kwh_matches_the_lp_net_value_of_a_kwh() -> None:
    """Intended meaning: net EUR per AC kWh, wear counted once on the stored kWh.

    ``charge_gain_per_ac_kwh`` subtracts ``wear * eta_charge``: that is the wear
    on the DC kWh one AC kWh stores, charged once (the LP charges it on the
    discharge side). With no hurdle the LP saving over not using the battery
    equals gain times the grid-charged kWh, so no wear is counted twice.
    """
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        charge_gain_per_ac_kwh,
    )

    wear = 0.02
    problem, plan, grid = _audit_plan(0.0, wear)
    assert problem.hurdle_eur_kwh == 0.0
    baseline = sum(
        load * price for load, price in zip([1.0] * 4, AUDIT_PRICES, strict=False)
    )
    saving = baseline - plan.objective_eur
    gain = charge_gain_per_ac_kwh(0.10, 0.80, AUDIT_ETA_C, 0.95, wear)
    assert gain > 0
    assert saving == pytest.approx(gain * grid, rel=1e-6)
    # Refutes "wear subtracted a second time": adding it again breaks the match.
    assert saving != pytest.approx((gain - wear * AUDIT_ETA_C) * grid, rel=1e-3)
