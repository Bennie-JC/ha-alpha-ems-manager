"""Objective-function audit: every LP term must be load-bearing (invented data).

Per term a base scenario is built, the term is removed or changed, and the
decision (the set of charge and discharge quarters) must differ. A margin well
above solver noise is used: the compared sets are asserted by size, not by an
exact schedule. Prices come from ``quarter_prices`` with synthetic rules.
"""

from __future__ import annotations

from dataclasses import replace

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
